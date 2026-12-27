from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .headless_multi_color_action_target import (
    HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
    _match_multi_color,
    prepare_headless_multi_color_action_target_assets,
)
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
from .models import RuntimeNode, RuntimePlan
from .runner import RuntimeProbeResult, RuntimeRunResult, run_minimal_runtime_plan
from .watcher_vision_event_lifecycle import build_watcher_vision_event_lifecycle_preflight

WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SCHEMA = "watcher_multi_color_headless_routing_report_v0_1"
WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT = "watcher_multi_color_headless_runtime_routing_prototype_v0_1"
WATCHER_MULTI_COLOR_HEADLESS_ROUTING_JSON = "watcher_multi_color_headless_routing.json"
WATCHER_MULTI_COLOR_HEADLESS_ROUTING_TXT = "watcher_multi_color_headless_routing.txt"
WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_SCHEMA = "watcher_multi_color_headless_routing_safety_report_v0_1"
WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_CONTRACT = "watcher_multi_color_headless_miss_stale_scope_safety_v0_1"
WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_JSON = "watcher_multi_color_headless_routing_safety.json"
WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_TXT = "watcher_multi_color_headless_routing_safety.txt"

_WATCHER_NODE = "watch_multi_color"
_MONITOR_NODE = "monitor_poll"
_TARGET_NODE = "target_from_watcher"
_INPUT_NODE = "click_target"


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        return str(value)


def _display_xy(value: dict[str, Any]) -> str:
    if not isinstance(value, dict) or value.get("x") is None or value.get("y") is None:
        return "-"
    return f"({value.get('x')},{value.get('y')})"


def _color_resource_id(node: RuntimeNode) -> str:
    binding = (getattr(node, "input_bindings", {}) or {}).get("color_points")
    if binding is None:
        return ""
    return str(
        getattr(binding, "resource_id", "")
        or getattr(binding, "source_node", "")
        or ""
    )


class WatcherMultiColorHeadlessProbeExecutor:
    """Prototype executor for watcher.multi_color_match only.

    The executor reuses the existing deterministic headless multi-color matcher
    through a temporary vision.multi_color_match proxy.  The compiled
    color_point_set resource binding is preserved, so all configured points are
    evaluated and the first configured point remains the ActionTarget anchor.
    """

    def __init__(
        self,
        plan: RuntimePlan,
        *,
        frame: Any,
        routing_report: dict[str, Any] | None = None,
        recognition_overrides: dict[str, Any] | None = None,
    ) -> None:
        self.plan = plan
        self.frame = frame
        self.routing_report = dict(routing_report or {})
        self.recognition_overrides = dict(recognition_overrides or {})

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        op = str(getattr(node, "op", "") or "")
        if op != "watcher_multi_color_match":
            return RuntimeProbeResult(
                False,
                False,
                f"watcher multi-color headless routing prototype only supports watcher_multi_color_match, got {op}",
            )
        proxy = RuntimeNode(
            id=str(getattr(node, "id", "") or _WATCHER_NODE),
            op="multi_color_match",
            params=dict(getattr(node, "params", {}) or {}),
            input_bindings=dict(getattr(node, "input_bindings", {}) or {}),
            enabled=bool(getattr(node, "enabled", True)),
        )
        result = _match_multi_color(self.frame, proxy, plan)
        recognition = dict(result.recognition_result or {})
        matched = bool(result.ok and result.matched and recognition.get("matched", False))
        watcher_name = str(
            (getattr(node, "params", {}) or {}).get(
                "watcher_name", getattr(node, "id", _WATCHER_NODE)
            )
            or _WATCHER_NODE
        )
        resource_id = _color_resource_id(node)
        metadata = recognition.setdefault("metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}
            recognition["metadata"] = metadata
        metadata.update(
            {
                "watcher_multi_color_headless_runtime_routing": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
                "watcher_headless_runtime_route": True,
                "watcher_v2": True,
                "watcher_name": watcher_name,
                "monitor_v2_ready": True,
                "headless_runtime_provider": SCREEN_MSS_HEADLESS_PROVIDER_ID,
                "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
                "color_points_resource_id": resource_id,
                "color_point_resource_input_v0_1": bool(resource_id),
                "routing_report": dict(self.routing_report),
            }
        )
        recognition.update(
            {
                "result_type": "watcher_multi_color_match",
                "op": "watcher_multi_color_match",
                "source_node": str(getattr(node, "id", _WATCHER_NODE) or _WATCHER_NODE),
                "source_port": "result",
                "matched": matched,
                "hit": matched,
                "watcher_v2": True,
                "watcher_name": watcher_name,
                "watcher_outcome": "found" if matched else "timeout",
                "watcher_attempts": 1,
                "watcher_elapsed_ms": 0,
                "stable_hits_required": 1,
                "stable_hits_current": 1 if matched else 0,
                "watcher_cooldown": 0.0,
                "cooldown_ms": 0,
                "cooldown_remaining_ms": 0,
                "rearm_on_disappear": False,
                "armed": True,
                "suppressed_by_cooldown": False,
                "suppressed_by_disarmed": False,
                "rearmed_by_disappear": False,
                "observed_present": matched,
                "headless_runtime_route": True,
                "headless_runtime_provider": SCREEN_MSS_HEADLESS_PROVIDER_ID,
                "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
            }
        )
        for key, value in self.recognition_overrides.items():
            if key == "metadata" and isinstance(value, dict):
                meta = recognition.setdefault("metadata", {})
                if isinstance(meta, dict):
                    meta.update(value)
                continue
            recognition[key] = value
        detail = f"watcher_multi_color headless route matched={matched} {result.detail}".strip()
        return RuntimeProbeResult(
            ok=bool(result.ok),
            matched=matched,
            detail=detail,
            recognition_result=_jsonable(recognition),
        )


def _runtime_result_focus(result: RuntimeRunResult) -> dict[str, Any]:
    watcher = dict(result.recognition_results.get(_WATCHER_NODE, {}))
    monitor = dict(result.recognition_results.get(_MONITOR_NODE, {}))
    monitor_output = dict(result.data_outputs.get(_MONITOR_NODE, {}))
    target = dict(result.action_targets.get(_TARGET_NODE, {}))
    input_result = dict(result.input_results.get(_INPUT_NODE, {}))
    target_meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
    input_meta = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    watcher_meta = watcher.get("metadata") if isinstance(watcher.get("metadata"), dict) else {}
    center = watcher.get("center") if isinstance(watcher.get("center"), dict) else {}
    anchor = watcher.get("anchor_point") if isinstance(watcher.get("anchor_point"), dict) else {}
    raw_input_xy = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    return _jsonable(
        {
            "schema_version": "watcher_multi_color_headless_routing_focus_v0_1",
            "watcher_node": _WATCHER_NODE,
            "monitor_node": _MONITOR_NODE,
            "target_node": _TARGET_NODE,
            "input_node": _INPUT_NODE,
            "watcher_matched": bool(watcher.get("matched", False)),
            "watcher_outcome": str(watcher.get("watcher_outcome", "") or ""),
            "recognition_center": dict(center),
            "anchor_point": dict(anchor),
            "anchor_name": str(watcher.get("anchor_name", "") or ""),
            "anchor_index": int(watcher.get("anchor_index", 0) or 0),
            "match_mode": str(watcher.get("match_mode", "") or ""),
            "point_count": int(watcher.get("point_count", 0) or 0),
            "matched_count": int(watcher.get("matched_count", 0) or 0),
            "failed_count": int(watcher.get("failed_count", 0) or 0),
            "matched_points": list(watcher.get("matched_points", []) or []),
            "failed_points": list(watcher.get("failed_points", []) or []),
            "color_points_resource_id": str(watcher_meta.get("color_points_resource_id", "") or ""),
            "resource_input_used": bool(watcher_meta.get("color_point_resource_input_v0_1", False)),
            "monitor_event_found": bool(monitor_output.get("event_found", monitor.get("matched", False))),
            "action_target_exists": bool(target),
            "action_target_xy": {"x": target.get("x"), "y": target.get("y")} if target else {},
            "input_executed": bool(input_result),
            "input_xy": dict(raw_input_xy) if isinstance(raw_input_xy, dict) else {},
            "input_backend": input_result.get("backend", ""),
            "input_dry_run": bool(input_result.get("dry_run", True)) if input_result else True,
            "real_input_enabled": bool(input_result.get("real_input_enabled", False)) if input_result else False,
            "target_source_kind": target.get("source_kind", ""),
            "consumed_watcher": target_meta.get("consumed_watcher", {}),
            "target_metadata": target_meta,
            "input_metadata": input_meta,
            "provider": watcher.get("headless_runtime_provider", ""),
            "coordinate_contract": watcher.get("coordinate_contract", ""),
            "headless_runtime_route": bool(watcher.get("headless_runtime_route", False)),
        }
    )


def _success_errors(
    result: RuntimeRunResult,
    focus: dict[str, Any],
    expected: dict[str, Any],
    lifecycle: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    if not result.ok:
        errors.append(f"runtime result not ok: {result.error or '-'}")
    if not bool(focus.get("watcher_matched")):
        errors.append("watcher_multi_color_match did not match")
    if not bool(focus.get("resource_input_used")):
        errors.append("color_points resource input was not used")
    if focus.get("color_points_resource_id") != "colors":
        errors.append(f"color_points resource id mismatch: {focus.get('color_points_resource_id') or '-'}")
    if focus.get("match_mode") != "all":
        errors.append("match_mode must be all")
    if int(focus.get("point_count", 0) or 0) != int(expected.get("point_count", 0) or 0):
        errors.append("point_count mismatch")
    if int(focus.get("matched_count", 0) or 0) != int(expected.get("point_count", 0) or 0):
        errors.append("not all multi-color points matched")
    if int(focus.get("failed_count", -1) or 0) != 0:
        errors.append("failed_count must be zero")
    if not bool(focus.get("monitor_event_found")):
        errors.append("monitor did not consume watcher multi-color event")
    if not bool(focus.get("action_target_exists")):
        errors.append("action target not created")
    if not bool(focus.get("input_executed")):
        errors.append("input dry-run not executed")
    for label in ("recognition_center", "anchor_point", "action_target_xy", "input_xy"):
        xy = focus.get(label) if isinstance(focus.get(label), dict) else {}
        if int(xy.get("x", -1) or -1) != int(expected.get("x", -2)) or int(xy.get("y", -1) or -1) != int(expected.get("y", -2)):
            errors.append(f"{label} mismatch: {xy} expected=({expected.get('x')},{expected.get('y')})")
    if focus.get("input_backend") != "dry_run" or not bool(focus.get("input_dry_run", False)):
        errors.append("input backend is not dry_run")
    if bool(focus.get("real_input_enabled", True)):
        errors.append("real_input_enabled must be False")
    if focus.get("provider") != SCREEN_MSS_HEADLESS_PROVIDER_ID:
        errors.append("provider mismatch")
    if focus.get("coordinate_contract") != HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT:
        errors.append("coordinate contract mismatch")
    if not bool(lifecycle.get("fresh_consumed")) or not bool(lifecycle.get("stale_rejected")) or not bool(lifecycle.get("scope_mismatch_rejected")):
        errors.append("event lifecycle guard did not pass")
    if bool(lifecycle.get("stale_target_reused", True)):
        errors.append("stale lifecycle case reused target")
    return errors


def build_watcher_multi_color_headless_action_target_routing(
    *,
    plan: RuntimePlan,
    project_root: str | Path,
    project_path: str | Path = "",
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        root = Path(project_root).resolve()
        assets = prepare_headless_multi_color_action_target_assets(root)
        lifecycle = build_watcher_vision_event_lifecycle_preflight(active_scope="battle", max_age_ms=500)
        routing_report = {
            "schema_version": "watcher_multi_color_headless_route_gate_v0_1",
            "runtime_routing_enabled": True,
            "route_nodes": [_WATCHER_NODE],
            "provider": SCREEN_MSS_HEADLESS_PROVIDER_ID,
            "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
            "event_lifecycle_guard": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
        }
        executor = WatcherMultiColorHeadlessProbeExecutor(
            plan,
            frame=assets["frame"],
            routing_report=routing_report,
        )
        result = run_minimal_runtime_plan(plan, watcher_probe_executor=executor)
        focus = _runtime_result_focus(result)
        errors = _success_errors(result, focus, assets["expected"], lifecycle)
        payload = {
            "schema_version": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SCHEMA,
            "contract": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
            "integration": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
            "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
            "ok": bool(result.ok and not errors),
            "project_path": str(project_path or ""),
            "project_name": project_name or getattr(plan, "project_name", ""),
            "project_root": str(root),
            "expected": dict(assets["expected"]),
            "focus": focus,
            "visited": list(result.visited),
            "run_control": dict(result.run_control),
            "watcher_result": dict(result.recognition_results.get(_WATCHER_NODE, {})),
            "monitor_result": dict(result.recognition_results.get(_MONITOR_NODE, {})),
            "action_target": dict(result.action_targets.get(_TARGET_NODE, {})),
            "input_result": dict(result.input_results.get(_INPUT_NODE, {})),
            "routing": routing_report,
            "event_lifecycle_preflight": lifecycle,
            "fresh_event_consumed": bool(lifecycle.get("fresh_consumed")),
            "stale_rejected": bool(lifecycle.get("stale_rejected")),
            "scope_mismatch_rejected": bool(lifecycle.get("scope_mismatch_rejected")),
            "stale_target_reused": bool(lifecycle.get("stale_target_reused", False)),
            "runtime_routing_enabled": True,
            "real_input": False,
            "errors": errors,
            "boundary": [
                "V4.26.2 prototypes watcher.multi_color_match headless runtime routing into the existing monitor/target/input dry-run path.",
                "The connected resource.color_point_set is authoritative; all enabled points are evaluated in match_mode=all and the first point is the ActionTarget anchor.",
                "V4.26.2 introduced the success route; V4.26.3 adds miss/stale/scope safety through the companion safety report.",
                "No real input, bound-window headless capture, DetectionBus, YOLO, OCR or LLM work is included.",
            ],
        }
    except Exception as exc:
        payload = {
            "schema_version": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SCHEMA,
            "contract": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
            "integration": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
            "ok": False,
            "project_path": str(project_path or ""),
            "error": str(exc),
            "errors": [str(exc)],
            "runtime_routing_enabled": False,
            "real_input": False,
            "boundary": ["V4.26.2 watcher multi-color headless routing prototype failed before validation completed."],
        }
    return _jsonable(payload)


def check_watcher_multi_color_headless_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT:
        errors.append("contract mismatch")
    if not bool(payload.get("runtime_routing_enabled", False)):
        errors.append("runtime_routing_enabled should be True for this prototype route")
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if not bool(focus.get("watcher_matched", False)):
        errors.append("watcher multi-color did not match")
    if not bool(focus.get("resource_input_used", False)):
        errors.append("color_points resource input was not used")
    if focus.get("match_mode") != "all":
        errors.append("match_mode must be all")
    if int(focus.get("point_count", 0) or 0) != 3:
        errors.append("point_count must be 3")
    if int(focus.get("matched_count", 0) or 0) != 3 or int(focus.get("failed_count", 0) or 0) != 0:
        errors.append("all three color points must match")
    if not bool(focus.get("monitor_event_found", False)):
        errors.append("monitor did not find event")
    if not bool(focus.get("action_target_exists", False)):
        errors.append("action target missing")
    if not bool(focus.get("input_executed", False)):
        errors.append("dry-run input missing")
    if focus.get("input_backend") != "dry_run":
        errors.append("input backend must be dry_run")
    if bool(focus.get("real_input_enabled", True)):
        errors.append("real input must be disabled")
    if not bool(payload.get("fresh_event_consumed", False)):
        errors.append("fresh_event_consumed must be True")
    if not bool(payload.get("stale_rejected", False)):
        errors.append("stale_rejected must be True")
    if not bool(payload.get("scope_mismatch_rejected", False)):
        errors.append("scope_mismatch_rejected must be True")
    if bool(payload.get("stale_target_reused", True)):
        errors.append("stale_target_reused must be False")
    errors.extend(str(e) for e in payload.get("errors", []) or [])
    return errors


def render_watcher_multi_color_headless_action_target_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    expected = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    anchor = focus.get("anchor_point") if isinstance(focus.get("anchor_point"), dict) else {}
    target = focus.get("action_target_xy") if isinstance(focus.get("action_target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = [
        "Automation Studio Watcher MultiColor Headless ActionTarget Routing v0.1",
        "=============================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path', '') or '-'}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"Visited: {' -> '.join(payload.get('visited', []) or [])}",
        f"Expected anchor: {_display_xy(expected)} name={expected.get('anchor_name')} points={expected.get('point_count')}",
        f"Watcher matched: {focus.get('watcher_matched')} outcome={focus.get('watcher_outcome')} provider={focus.get('provider')}",
        f"Color resource: id={focus.get('color_points_resource_id') or '-'} used={focus.get('resource_input_used')}",
        f"Recognition center: {_display_xy(rec)} anchor={_display_xy(anchor)} name={focus.get('anchor_name')} index={focus.get('anchor_index')}",
        f"MultiColor: mode={focus.get('match_mode')} matched={focus.get('matched_count')}/{focus.get('point_count')} failed={focus.get('failed_count')}",
        f"Monitor event found: {focus.get('monitor_event_found')}",
        f"ActionTarget xy: {_display_xy(target)} exists={focus.get('action_target_exists')}",
        f"Input dry-run xy: {_display_xy(inp)} executed={focus.get('input_executed')} backend={focus.get('input_backend')} real_input={focus.get('real_input_enabled')}",
        f"Event lifecycle: fresh_consumed={payload.get('fresh_event_consumed')} stale_rejected={payload.get('stale_rejected')} scope_mismatch_rejected={payload.get('scope_mismatch_rejected')} stale_target_reused={payload.get('stale_target_reused')}",
        f"Coordinate contract: {payload.get('coordinate_contract', '')}",
        "Errors:",
    ]
    errors = payload.get("errors", []) or []
    lines.extend([f"  - {error}" for error in errors] if errors else ["  - none"])
    lines.append("")
    return "\n".join(lines)


def write_watcher_multi_color_headless_action_target_report(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / WATCHER_MULTI_COLOR_HEADLESS_ROUTING_JSON
    txt_path = out / WATCHER_MULTI_COLOR_HEADLESS_ROUTING_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_watcher_multi_color_headless_action_target_text(payload), encoding="utf-8")
    return {
        WATCHER_MULTI_COLOR_HEADLESS_ROUTING_JSON: json_path,
        WATCHER_MULTI_COLOR_HEADLESS_ROUTING_TXT: txt_path,
    }

def _set_node_params(plan: RuntimePlan, node_id: str, updates: dict[str, Any]) -> RuntimePlan:
    updated = deepcopy(plan)
    for node in updated.nodes:
        if str(getattr(node, "id", "")) == node_id:
            params = dict(getattr(node, "params", {}) or {})
            params.update(updates)
            node.params = params
            break
    return updated


def _set_multi_color_resource_points(plan: RuntimePlan, *, miss: bool) -> RuntimePlan:
    updated = deepcopy(plan)
    points = [
        {"name": "anchor", "x": 370, "y": 213, "color": "#203040" if miss else "#F0AA5A", "tolerance": 4, "enabled": True},
        {"name": "guard_a", "x": 384, "y": 226, "color": "#67D39E", "tolerance": 4, "enabled": True},
        {"name": "guard_b", "x": 356, "y": 202, "color": "#2F80ED", "tolerance": 4, "enabled": True},
    ]
    for resource in updated.resources:
        if str(getattr(resource, "id", "")) == "colors":
            value = dict(getattr(resource, "value", {}) or {})
            value.update({"space": "screen", "points": points})
            resource.value = value
            break
    return updated


def _old_created_at_iso(*, seconds: int = 10) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=max(1, int(seconds)))).isoformat(timespec="milliseconds")


def _safety_case_reason(result: RuntimeRunResult) -> str:
    monitor = dict(result.recognition_results.get(_MONITOR_NODE, {}))
    target_output = dict(result.data_outputs.get(_TARGET_NODE, {}))
    target_recognition = target_output.get("recognition") if isinstance(target_output.get("recognition"), dict) else {}
    for source in (target_recognition, monitor):
        if not isinstance(source, dict):
            continue
        for key in (
            "event_freshness_gate_rejection_reason",
            "monitor_scope_gate_rejection_reason",
            "scope_gate_rejection_reason",
        ):
            value = str(source.get(key, "") or "")
            if value:
                return value
        metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
        for key in ("event_freshness_gate_v1", "monitor_scope_gate_v1", "scope_gate_v1"):
            gate = metadata.get(key) if isinstance(metadata, dict) else None
            if isinstance(gate, dict) and str(gate.get("rejection_reason", "") or ""):
                return str(gate.get("rejection_reason", "") or "")
    watcher = dict(result.recognition_results.get(_WATCHER_NODE, {}))
    if not bool(watcher.get("matched", False)):
        return "watcher_multi_color_no_match_no_action_target"
    return ""


def _build_multi_color_safety_case(
    *,
    case: str,
    plan: RuntimePlan,
    project_root: Path,
) -> dict[str, Any]:
    assets = prepare_headless_multi_color_action_target_assets(project_root)
    case_plan = _set_multi_color_resource_points(plan, miss=case == "miss")
    recognition_overrides: dict[str, Any] = {}
    if case == "stale":
        case_plan = _set_node_params(case_plan, _MONITOR_NODE, {"max_age_ms": 500})
        case_plan = _set_node_params(case_plan, _TARGET_NODE, {"max_age_ms": 500})
        recognition_overrides = {
            "created_at": _old_created_at_iso(seconds=10),
            "metadata": {"forced_stale_for_safety_case": True},
        }
    elif case == "scope_mismatch":
        case_plan = _set_node_params(case_plan, _MONITOR_NODE, {"scope": "battle", "scope_policy": "active_scope"})
        recognition_overrides = {"metadata": {"forced_scope_mismatch_for_safety_case": True}}

    routing_report = {
        "schema_version": "watcher_multi_color_headless_route_gate_v0_1",
        "runtime_routing_enabled": True,
        "route_nodes": [_WATCHER_NODE],
        "provider": SCREEN_MSS_HEADLESS_PROVIDER_ID,
        "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
        "event_lifecycle_guard": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_CONTRACT,
        "safety_case": case,
    }
    executor = WatcherMultiColorHeadlessProbeExecutor(
        case_plan,
        frame=assets["frame"],
        routing_report=routing_report,
        recognition_overrides=recognition_overrides,
    )
    result = run_minimal_runtime_plan(case_plan, watcher_probe_executor=executor)
    focus = _runtime_result_focus(result)
    reason = _safety_case_reason(result)
    safe_no_input = not bool(focus.get("input_executed", False))
    safe_no_target = not bool(focus.get("action_target_exists", False))
    monitor_no_event = not bool(focus.get("monitor_event_found", False))
    errors: list[str] = []

    if case == "hit_success":
        expected = assets.get("expected", {}) if isinstance(assets.get("expected"), dict) else {}
        errors = _success_errors(
            result,
            focus,
            expected,
            {"fresh_consumed": True, "stale_rejected": True, "scope_mismatch_rejected": True, "stale_target_reused": False},
        )
        case_ok = bool(result.ok and not errors and focus.get("input_executed") and focus.get("action_target_exists"))
        reason = reason or "watcher_multi_color_hit_action_target_routed"
    else:
        if not result.ok:
            errors.append(f"runtime result not ok: {result.error or '-'}")
        if bool(focus.get("action_target_exists", False)):
            errors.append("unsafe action target created")
        if bool(focus.get("input_executed", False)):
            errors.append("unsafe input executed")
        if bool(focus.get("real_input_enabled", False)):
            errors.append("real input must stay disabled")
        if case == "miss" and bool(focus.get("watcher_matched", False)):
            errors.append("miss case unexpectedly matched watcher")
        if case == "stale" and reason != "event_stale_or_expired":
            errors.append(f"stale case reason mismatch: {reason or '-'}")
        if case == "scope_mismatch" and reason != "scope_mismatch":
            errors.append(f"scope case reason mismatch: {reason or '-'}")
        if not reason:
            errors.append("safety rejection reason missing")
        case_ok = bool(result.ok and safe_no_target and safe_no_input and not errors)

    return _jsonable(
        {
            "case": case,
            "ok": bool(case_ok),
            "reason": reason,
            "safe_no_input": bool(safe_no_input),
            "safe_no_action_target": bool(safe_no_target),
            "monitor_no_event": bool(monitor_no_event),
            "visited": list(result.visited),
            "focus": focus,
            "watcher_result": dict(result.recognition_results.get(_WATCHER_NODE, {})),
            "monitor_result": dict(result.recognition_results.get(_MONITOR_NODE, {})),
            "target_output": dict(result.data_outputs.get(_TARGET_NODE, {})),
            "action_target": dict(result.action_targets.get(_TARGET_NODE, {})),
            "input_result": dict(result.input_results.get(_INPUT_NODE, {})),
            "expected": dict(assets.get("expected", {})) if isinstance(assets.get("expected"), dict) else {},
            "errors": errors,
        }
    )


def build_watcher_multi_color_headless_action_target_safety(
    *,
    plan: RuntimePlan,
    project_root: str | Path,
    project_path: str | Path = "",
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
    case_filter: str = "all",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    root = Path(project_root).resolve()
    selected = str(case_filter or "all")
    cases = ["hit_success", "miss", "stale", "scope_mismatch"] if selected in {"", "all"} else [selected]
    valid = {"hit_success", "miss", "stale", "scope_mismatch"}
    errors: list[str] = []
    case_payloads: list[dict[str, Any]] = []
    for case in cases:
        if case not in valid:
            errors.append(f"unknown safety case: {case}")
            continue
        try:
            case_payloads.append(_build_multi_color_safety_case(case=case, plan=plan, project_root=root))
        except Exception as exc:
            case_payloads.append({"case": case, "ok": False, "errors": [str(exc)], "reason": str(exc)})
    for case_payload in case_payloads:
        for error in case_payload.get("errors", []) or []:
            errors.append(f"{case_payload.get('case')}: {error}")
    miss = next((c for c in case_payloads if c.get("case") == "miss"), {})
    stale = next((c for c in case_payloads if c.get("case") == "stale"), {})
    scope = next((c for c in case_payloads if c.get("case") == "scope_mismatch"), {})
    payload = {
        "schema_version": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_SCHEMA,
        "contract": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_CONTRACT,
        "integration": WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
        "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
        "coordinate_contract": HEADLESS_MULTI_COLOR_ANCHOR_CONTRACT,
        "ok": bool(case_payloads and all(bool(c.get("ok", False)) for c in case_payloads) and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or getattr(plan, "project_name", ""),
        "project_root": str(root),
        "case_filter": selected,
        "cases": case_payloads,
        "runtime_routing_enabled": True,
        "real_input": False,
        "miss_safe_no_input": bool(miss.get("safe_no_input", False)) if miss else None,
        "stale_safe_no_input": bool(stale.get("safe_no_input", False)) if stale else None,
        "scope_safe_no_input": bool(scope.get("safe_no_input", False)) if scope else None,
        "stale_target_reused": any(bool(c.get("action_target", {})) for c in case_payloads if c.get("case") in {"miss", "stale", "scope_mismatch"}),
        "errors": errors,
        "boundary": [
            "V4.26.3 hardens watcher.multi_color_match miss/stale/scope safety for the V4.26.2 headless route.",
            "Miss, stale and scope-mismatched multi-color watcher events must not create ActionTarget and must not execute input dry-run.",
            "The connected resource.color_point_set remains authoritative; all enabled points are evaluated and the first configured point remains the anchor.",
            "No real input, RuntimePlan schema change, bound-window headless capture, DetectionBus, YOLO, OCR or LLM work is included.",
        ],
    }
    return _jsonable(payload)


def check_watcher_multi_color_headless_action_target_safety_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_CONTRACT:
        errors.append("contract mismatch")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be disabled")
    if bool(payload.get("stale_target_reused", True)):
        errors.append("stale_target_reused must be False")
    cases = payload.get("cases") if isinstance(payload.get("cases"), list) else []
    if not cases:
        errors.append("no safety cases were executed")
    for case in cases:
        if not isinstance(case, dict):
            errors.append("invalid safety case payload")
            continue
        name = str(case.get("case", "") or "")
        if not bool(case.get("ok", False)):
            errors.append(f"case {name or '<unknown>'} not ok")
        if name in {"miss", "stale", "scope_mismatch"}:
            if not bool(case.get("safe_no_input", False)):
                errors.append(f"case {name} executed input")
            if not bool(case.get("safe_no_action_target", False)):
                errors.append(f"case {name} created action target")
        if name == "miss" and str(case.get("reason", "") or "") != "watcher_multi_color_no_match_no_action_target":
            errors.append("miss reason mismatch")
        if name == "stale" and str(case.get("reason", "") or "") != "event_stale_or_expired":
            errors.append("stale reason mismatch")
        if name == "scope_mismatch" and str(case.get("reason", "") or "") != "scope_mismatch":
            errors.append("scope mismatch reason mismatch")
    errors.extend(str(e) for e in payload.get("errors", []) or [])
    return errors


def render_watcher_multi_color_headless_action_target_safety_text(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Watcher MultiColor Headless Routing Safety v0.1",
        "============================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path', '') or '-'}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"stale_target_reused={payload.get('stale_target_reused')} real_input={payload.get('real_input')}",
        "",
        "Safety cases:",
    ]
    for case in payload.get("cases", []) or []:
        if not isinstance(case, dict):
            continue
        focus = case.get("focus") if isinstance(case.get("focus"), dict) else {}
        target_xy = focus.get("action_target_xy") if isinstance(focus.get("action_target_xy"), dict) else {}
        input_xy = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
        lines.append(
            "  - "
            f"case={case.get('case')} ok={case.get('ok')} reason={case.get('reason') or '-'} "
            f"matched={focus.get('matched_count')}/{focus.get('point_count')} failed={focus.get('failed_count')} "
            f"watcher_matched={focus.get('watcher_matched')} monitor_event_found={focus.get('monitor_event_found')} "
            f"ActionTarget=({target_xy.get('x', '-')},{target_xy.get('y', '-')}) exists={focus.get('action_target_exists')} "
            f"Input=({input_xy.get('x', '-')},{input_xy.get('y', '-')}) executed={focus.get('input_executed')} "
            f"safe_no_input={case.get('safe_no_input')}"
        )
    if not payload.get("cases"):
        lines.append("  - none")
    errors = payload.get("errors", []) or []
    lines.append("")
    lines.append("Errors: " + ("-" if not errors else ", ".join(str(x) for x in errors)))
    lines.append("")
    lines.append("Boundary:")
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_watcher_multi_color_headless_action_target_safety_report(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_JSON
    txt_path = out / WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_watcher_multi_color_headless_action_target_safety_text(payload), encoding="utf-8")
    return {
        WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_JSON: json_path,
        WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_TXT: txt_path,
    }

