from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_preflight import DetectionBusPrototype
from .headless_multi_color_action_target import prepare_headless_multi_color_action_target_assets
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .watcher_multi_color_headless_routing import WatcherMultiColorHeadlessProbeExecutor

DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_SCHEMA = "detection_bus_watcher_multi_color_publish_report_v0_1"
DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_CONTRACT = "detection_bus_watcher_multi_color_dual_write_publish_prototype_v0_1"
DETECTION_BUS_WATCHER_MULTI_COLOR_PARITY_CONTRACT = "legacy_event_detection_bus_watcher_multi_color_parity_v0_1"
DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_JSON = "detection_bus_watcher_multi_color_publish.json"
DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_TXT = "detection_bus_watcher_multi_color_publish.txt"

_WATCHER_NODE = "watch_multi_color"
_MONITOR_NODE = "monitor_poll"
_TARGET_NODE = "target_from_watcher"
_INPUT_NODE = "click_target"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return deepcopy(value) if isinstance(value, list) else []


def _legacy_payload(legacy: dict[str, Any]) -> dict[str, Any]:
    return _dict(legacy.get("payload"))


def _compare(legacy: dict[str, Any], envelope: dict[str, Any]) -> dict[str, Any]:
    legacy_payload = _legacy_payload(legacy)
    payload = _dict(envelope.get("payload"))
    legacy_metadata = _dict(legacy_payload.get("metadata"))
    checks = {
        "run_id": str(legacy.get("run_id", "")) == str(envelope.get("run_id", "")),
        "frame_id": str(legacy.get("frame_id", "")) == str(envelope.get("frame_id", "")),
        "source": str(envelope.get("source", "")) == "watcher.multi_color_match",
        "source_node": str(legacy.get("source_node", "")) == str(envelope.get("source_node", "")) == _WATCHER_NODE,
        "source_op": str(envelope.get("source_op", "")) == "watcher_multi_color_match",
        "source_type": str(legacy.get("source_type", "")) == str(envelope.get("source_type", "")) == "watcher",
        "scope": str(legacy.get("scope", "")) == str(envelope.get("scope", "")),
        "coordinate_space": str(legacy.get("coordinate_space", "")) == str(envelope.get("coordinate_space", "")),
        "ttl_ms": int(legacy.get("ttl_ms", 0) or 0) == int(envelope.get("ttl_ms", 0) or 0),
        "matched": bool(legacy.get("matched", False)) == bool(payload.get("matched", False)),
        "score": abs(float(legacy.get("score", 0.0) or 0.0) - float(payload.get("score", 0.0) or 0.0)) < 1e-9,
        "threshold": abs(float(legacy.get("threshold", 0.0) or 0.0) - float(payload.get("threshold", 0.0) or 0.0)) < 1e-9,
        "point": _dict(legacy.get("point")) == _dict(payload.get("point")),
        "box": _dict(legacy.get("box")) == _dict(payload.get("box")),
        "result_type": str(legacy.get("result_type", "")) == str(payload.get("result_type", "")) == "watcher_multi_color_match",
        "watcher_outcome": str(legacy_payload.get("watcher_outcome", "")) == str(payload.get("watcher_outcome", "")),
        "match_mode": str(legacy_payload.get("match_mode", "")) == str(payload.get("match_mode", "")),
        "anchor_name": str(legacy_payload.get("anchor_name", "")) == str(payload.get("anchor_name", "")),
        "anchor_index": int(legacy_payload.get("anchor_index", 0) or 0) == int(payload.get("anchor_index", 0) or 0),
        "anchor_point": _dict(legacy_payload.get("anchor_point")) == _dict(payload.get("anchor_point")),
        "points": _list(legacy_payload.get("points")) == _list(payload.get("points")),
        "matched_points": _list(legacy_payload.get("matched_points")) == _list(payload.get("matched_points")),
        "failed_points": _list(legacy_payload.get("failed_points")) == _list(payload.get("failed_points")),
        "point_count": int(legacy_payload.get("point_count", 0) or 0) == int(payload.get("point_count", 0) or 0),
        "matched_count": int(legacy_payload.get("matched_count", 0) or 0) == int(payload.get("matched_count", 0) or 0),
        "failed_count": int(legacy_payload.get("failed_count", 0) or 0) == int(payload.get("failed_count", 0) or 0),
        "tolerance": int(legacy_metadata.get("tolerance", 0) or 0) == int(payload.get("tolerance", 0) or 0),
        "color_points_resource_id": str(legacy_metadata.get("color_points_resource_id", "")) == str(payload.get("color_points_resource_id", "")),
        "resource_input_used": bool(legacy_metadata.get("color_point_resource_input_v0_1", False)) == bool(payload.get("color_point_resource_input_v0_1", False)),
        "legacy_event_link": str(payload.get("legacy_event_id", "")) == str(legacy.get("event_id", "")),
    }
    return {
        "schema_version": "detection_bus_watcher_multi_color_parity_result_v0_1",
        "contract": DETECTION_BUS_WATCHER_MULTI_COLOR_PARITY_CONTRACT,
        "matched": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": [key for key, value in checks.items() if not value],
    }


def build_detection_bus_watcher_multi_color_publish(
    *,
    plan: RuntimePlan,
    project_root: str | Path,
    project_path: str | Path = "",
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    root = Path(project_root).resolve()
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    runtime_plan = deepcopy(plan)
    runtime_plan.settings = dict(runtime_plan.settings or {})
    runtime_plan.settings["event_ttl_ms"] = 1000
    runtime_plan.settings["event_max_age_ms"] = 1000

    assets = prepare_headless_multi_color_action_target_assets(root)
    routing_report = {
        "schema_version": "detection_bus_watcher_multi_color_publish_route_v0_1",
        "runtime_routing_enabled": True,
        "detection_bus_v2_publish_enabled": True,
        "monitor_consumes_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "legacy_event_authoritative": True,
    }
    executor = WatcherMultiColorHeadlessProbeExecutor(
        runtime_plan,
        frame=assets["frame"],
        routing_report=routing_report,
    )
    run_id = "run_detection_bus_watcher_multi_color_publish"
    control = create_run_control(run_id=run_id)
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        runtime_plan,
        watcher_probe_executor=executor,
        run_control=control,
        detection_bus_v2=bus,
    )

    legacy_candidates = [
        dict(item)
        for item in result.detection_events
        if str(item.get("source_node", "")) == _WATCHER_NODE
        and str(item.get("source_type", "")) == "watcher"
        and str(item.get("result_type", "")) == "watcher_multi_color_match"
    ]
    bus_events = [
        dict(item)
        for item in result.detection_bus_v2_events
        if str(item.get("source_node", "")) == _WATCHER_NODE
        and str(item.get("source_op", "")) == "watcher_multi_color_match"
    ]
    envelope = bus_events[0] if bus_events else {}
    envelope_payload = _dict(envelope.get("payload"))
    linked_legacy_id = str(envelope_payload.get("legacy_event_id", "") or "")
    legacy_events = [item for item in legacy_candidates if str(item.get("event_id", "")) == linked_legacy_id]
    legacy = legacy_events[0] if legacy_events else {}
    parity = _compare(legacy, envelope) if legacy and envelope else {
        "schema_version": "detection_bus_watcher_multi_color_parity_result_v0_1",
        "contract": DETECTION_BUS_WATCHER_MULTI_COLOR_PARITY_CONTRACT,
        "matched": False,
        "passed": 0,
        "total": 0,
        "checks": {},
        "failed_fields": ["legacy_or_detection_bus_event_missing"],
    }

    monitor_output = _dict(result.data_outputs.get(_MONITOR_NODE))
    target = _dict(result.action_targets.get(_TARGET_NODE))
    input_result = _dict(result.input_results.get(_INPUT_NODE))

    errors: list[str] = []
    if not result.ok:
        errors.append(f"runtime failed: {result.error or '-'}")
    if len(legacy_events) != 1:
        errors.append(f"linked legacy watcher event count must be 1, got {len(legacy_events)}")
    if len(bus_events) != 1:
        errors.append(f"DetectionBus watcher event count must be 1, got {len(bus_events)}")
    if not bool(parity.get("matched", False)):
        errors.append(f"dual-write parity mismatch: {parity.get('failed_fields', [])}")
    if int(result.detection_bus_v2.get("claimed_event_count", 0) or 0) != 0:
        errors.append("DetectionBus event must remain unclaimed in publish-only prototype")
    if int(result.detection_bus_v2.get("acked_event_count", 0) or 0) != 0:
        errors.append("DetectionBus event must remain unacked in publish-only prototype")
    if not bool(monitor_output.get("event_found", False)):
        errors.append("legacy Monitor path did not consume watcher event")
    if not target:
        errors.append("legacy ActionTarget path did not produce target")
    if not input_result or str(input_result.get("backend", "")) != "dry_run":
        errors.append("legacy input path must remain dry_run")

    return {
        "schema_version": DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_SCHEMA,
        "contract": DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_CONTRACT,
        "parity_contract": DETECTION_BUS_WATCHER_MULTI_COLOR_PARITY_CONTRACT,
        "ok": not errors,
        "project_path": str(project_path or ""),
        "project_name": str(project_name or getattr(runtime_plan, "project_name", "")),
        "project_root": str(root),
        "run_id": result.run_id,
        "visited": list(result.visited),
        "legacy_event_candidate_count": len(legacy_candidates),
        "legacy_event_count": len(legacy_events),
        "detection_bus_event_count": len(bus_events),
        "legacy_event": legacy,
        "detection_bus_event": envelope,
        "dual_write_parity": parity,
        "detection_bus_snapshot": dict(result.detection_bus_v2),
        "publish_results": list(result.detection_bus_v2_publish_results),
        "match_mode": str(envelope_payload.get("match_mode", "")),
        "anchor_name": str(envelope_payload.get("anchor_name", "")),
        "anchor_index": int(envelope_payload.get("anchor_index", 0) or 0),
        "anchor_point": _dict(envelope_payload.get("anchor_point")),
        "tolerance": int(envelope_payload.get("tolerance", 0) or 0),
        "point_count": int(envelope_payload.get("point_count", 0) or 0),
        "matched_count": int(envelope_payload.get("matched_count", 0) or 0),
        "failed_count": int(envelope_payload.get("failed_count", 0) or 0),
        "color_points_resource_id": str(envelope_payload.get("color_points_resource_id", "")),
        "resource_input_used": bool(envelope_payload.get("color_point_resource_input_v0_1", False)),
        "legacy_monitor_event_found": bool(monitor_output.get("event_found", False)),
        "legacy_action_target": dict(target),
        "legacy_input_result": dict(input_result),
        "runtime_integration_enabled": True,
        "watcher_multi_color_publish_enabled": True,
        "feature_flag_default": False,
        "publish_requires_explicit_detection_bus": True,
        "legacy_event_authoritative": True,
        "monitor_consumes_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "watcher.multi_color_match is dual-written to DetectionBus v2 while the existing EventBus remains authoritative.",
            "Only existing legacy multi-color fields and per-point observations are mirrored; no new color schema is introduced.",
            "DetectionBus query, claim, ack, projection and controlled routing are not enabled for this producer.",
            "Monitor, ActionTarget and input continue to consume only the legacy watcher_result path.",
            "No RuntimePlan schema change and no real input dispatch.",
        ],
    }


def check_detection_bus_watcher_multi_color_publish(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_CONTRACT:
        errors.append("contract mismatch")
    if not bool(payload.get("runtime_integration_enabled", False)):
        errors.append("runtime integration must be enabled")
    if not bool(payload.get("watcher_multi_color_publish_enabled", False)):
        errors.append("watcher multi-color publish must be enabled")
    if bool(payload.get("feature_flag_default", True)):
        errors.append("watcher multi-color DetectionBus publish must remain default-off")
    if not bool(payload.get("publish_requires_explicit_detection_bus", False)):
        errors.append("watcher multi-color publish must require an explicitly supplied DetectionBus")
    if not bool(payload.get("legacy_event_authoritative", False)):
        errors.append("legacy event path must remain authoritative")
    if bool(payload.get("monitor_consumes_detection_bus", True)):
        errors.append("Monitor must not consume DetectionBus for watcher.multi_color_match in V4.32.1")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus in V4.32.1")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be false")
    return list(dict.fromkeys(errors))


def render_detection_bus_watcher_multi_color_publish(payload: dict[str, Any]) -> str:
    legacy = _dict(payload.get("legacy_event"))
    event = _dict(payload.get("detection_bus_event"))
    parity = _dict(payload.get("dual_write_parity"))
    event_payload = _dict(event.get("payload"))
    anchor = _dict(event_payload.get("anchor_point"))
    lines = [
        "DetectionBus Watcher Multi-Color Publish Prototype",
        "==================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Parity: {payload.get('parity_contract')}",
        f"OK: {payload.get('ok')}",
        f"Legacy authoritative: {payload.get('legacy_event_authoritative')}",
        f"Feature flag default: {payload.get('feature_flag_default')}",
        f"Explicit DetectionBus required: {payload.get('publish_requires_explicit_detection_bus')}",
        f"Monitor consumes DetectionBus: {payload.get('monitor_consumes_detection_bus')}",
        f"ActionTarget consumes DetectionBus: {payload.get('action_target_consumes_detection_bus')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Dual write:",
        f"  legacy_event_id={legacy.get('event_id')} detection_bus_event_id={event.get('event_id')}",
        f"  source={event.get('source')} node={event.get('source_node')} op={event.get('source_op')}",
        f"  mode={event_payload.get('match_mode')} anchor={event_payload.get('anchor_name')}[{event_payload.get('anchor_index')}] ({anchor.get('x')},{anchor.get('y')})",
        f"  tolerance={event_payload.get('tolerance')} points={event_payload.get('point_count')} matched={event_payload.get('matched_count')} failed={event_payload.get('failed_count')}",
        f"  resource={event_payload.get('color_points_resource_id')} resource_input_used={event_payload.get('color_point_resource_input_v0_1')}",
        "",
        "Parity checks:",
        f"  matched={parity.get('matched')} passed={parity.get('passed')}/{parity.get('total')}",
        f"  failed_fields={parity.get('failed_fields')}",
        "",
        "Legacy route:",
        f"  monitor_event_found={payload.get('legacy_monitor_event_found')}",
        f"  action_target_exists={bool(payload.get('legacy_action_target'))}",
        f"  input_backend={_dict(payload.get('legacy_input_result')).get('backend', '-')}",
        f"  detection_bus_claimed={_dict(payload.get('detection_bus_snapshot')).get('claimed_event_count', 0)}",
        f"  detection_bus_acked={_dict(payload.get('detection_bus_snapshot')).get('acked_event_count', 0)}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_watcher_multi_color_publish(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_JSON
    txt_path = out / DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_watcher_multi_color_publish(payload), encoding="utf-8")
    return json_path, txt_path
