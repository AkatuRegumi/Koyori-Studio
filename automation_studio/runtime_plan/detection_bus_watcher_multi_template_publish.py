from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .detection_bus_preflight import DetectionBusPrototype
from .headless_multi_template_action_target import prepare_headless_multi_template_action_target_assets
from .models import RuntimePlan
from .run_control import create_run_control
from .runner import run_minimal_runtime_plan
from .watcher_multi_template_headless_routing import WatcherMultiTemplateHeadlessProbeExecutor

DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_SCHEMA = "detection_bus_watcher_multi_template_publish_report_v0_1"
DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_CONTRACT = "detection_bus_watcher_multi_template_dual_write_publish_prototype_v0_1"
DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PARITY_CONTRACT = "legacy_event_detection_bus_watcher_multi_template_parity_v0_1"
DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_JSON = "detection_bus_watcher_multi_template_publish.json"
DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_TXT = "detection_bus_watcher_multi_template_publish.txt"

_WATCHER_NODE = "watch_multi_template"
_MONITOR_NODE = "monitor_poll"
_TARGET_NODE = "target_from_watcher"
_INPUT_NODE = "click_target"
_EXPECTED_TEMPLATE = "target_button"


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return deepcopy(value) if isinstance(value, list) else []


def _legacy_payload(legacy: dict[str, Any]) -> dict[str, Any]:
    return _dict(legacy.get("payload"))


def _compare(legacy: dict[str, Any], envelope: dict[str, Any]) -> dict[str, Any]:
    legacy_payload = _legacy_payload(legacy)
    payload = _dict(envelope.get("payload"))
    legacy_candidates = _list(legacy_payload.get("candidates"))
    bus_candidates = _list(payload.get("candidates"))
    legacy_index = int(legacy_payload.get("matched_index", -1) if legacy_payload.get("matched_index") is not None else -1)
    legacy_priority = int(legacy_payload.get("template_priority", 0) or 0)
    if legacy_priority == 0 and 0 <= legacy_index < len(legacy_candidates):
        selected = legacy_candidates[legacy_index] if isinstance(legacy_candidates[legacy_index], dict) else {}
        legacy_priority = int(selected.get("priority", 0) or 0)
    checks = {
        "run_id": str(legacy.get("run_id", "")) == str(envelope.get("run_id", "")),
        "frame_id": str(legacy.get("frame_id", "")) == str(envelope.get("frame_id", "")),
        "source": str(envelope.get("source", "")) == "watcher.multi_template_match",
        "source_node": str(legacy.get("source_node", "")) == str(envelope.get("source_node", "")) == _WATCHER_NODE,
        "source_op": str(envelope.get("source_op", "")) == "watcher_multi_template_match",
        "source_type": str(legacy.get("source_type", "")) == str(envelope.get("source_type", "")) == "watcher",
        "scope": str(legacy.get("scope", "")) == str(envelope.get("scope", "")),
        "coordinate_space": str(legacy.get("coordinate_space", "")) == str(envelope.get("coordinate_space", "")),
        "ttl_ms": int(legacy.get("ttl_ms", 0) or 0) == int(envelope.get("ttl_ms", 0) or 0),
        "matched": bool(legacy.get("matched", False)) == bool(payload.get("matched", False)),
        "score": abs(float(legacy.get("score", 0.0) or 0.0) - float(payload.get("score", 0.0) or 0.0)) < 1e-9,
        "threshold": abs(float(legacy.get("threshold", 0.0) or 0.0) - float(payload.get("threshold", 0.0) or 0.0)) < 1e-9,
        "point": _dict(legacy.get("point")) == _dict(payload.get("point")),
        "box": _dict(legacy.get("box")) == _dict(payload.get("box")),
        "result_type": str(legacy.get("result_type", "")) == str(payload.get("result_type", "")) == "watcher_multi_template_match",
        "watcher_outcome": str(legacy_payload.get("watcher_outcome", "")) == str(payload.get("watcher_outcome", "")),
        "matched_template": str(legacy_payload.get("matched_template", "")) == str(payload.get("matched_template", "")) == _EXPECTED_TEMPLATE,
        "matched_index": int(legacy_payload.get("matched_index", -1) if legacy_payload.get("matched_index") is not None else -1) == int(payload.get("matched_index", -1) if payload.get("matched_index") is not None else -1),
        "selection_mode": str(legacy_payload.get("selection_mode", "")) == str(payload.get("selection_mode", "")) == "priority_then_score",
        "template_priority": legacy_priority == int(payload.get("template_priority", 0) or 0),
        "candidate_count": len(legacy_candidates) == int(payload.get("candidate_count", -1) or 0) == len(bus_candidates),
        "candidates": legacy_candidates == bus_candidates,
        "legacy_event_link": str(payload.get("legacy_event_id", "")) == str(legacy.get("event_id", "")),
    }
    return {
        "schema_version": "detection_bus_watcher_multi_template_parity_result_v0_1",
        "contract": DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PARITY_CONTRACT,
        "matched": all(checks.values()),
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
        "checks": checks,
        "failed_fields": [key for key, value in checks.items() if not value],
    }


def build_detection_bus_watcher_multi_template_publish(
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

    assets = prepare_headless_multi_template_action_target_assets(root)
    routing_report = {
        "schema_version": "detection_bus_watcher_multi_template_publish_route_v0_1",
        "runtime_routing_enabled": True,
        "detection_bus_v2_publish_enabled": True,
        "monitor_consumes_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "legacy_event_authoritative": True,
    }
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        runtime_plan,
        project_root=root,
        frame=assets["frame"],
        routing_report=routing_report,
    )
    run_id = "run_detection_bus_watcher_multi_template_publish"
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
        and str(item.get("result_type", "")) == "watcher_multi_template_match"
    ]
    bus_events = [
        dict(item)
        for item in result.detection_bus_v2_events
        if str(item.get("source_node", "")) == _WATCHER_NODE
        and str(item.get("source_op", "")) == "watcher_multi_template_match"
    ]
    envelope = bus_events[0] if bus_events else {}
    envelope_payload = _dict(envelope.get("payload"))
    linked_legacy_id = str(envelope_payload.get("legacy_event_id", "") or "")
    legacy_events = [item for item in legacy_candidates if str(item.get("event_id", "")) == linked_legacy_id]
    legacy = legacy_events[0] if legacy_events else {}
    parity = _compare(legacy, envelope) if legacy and envelope else {
        "schema_version": "detection_bus_watcher_multi_template_parity_result_v0_1",
        "contract": DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PARITY_CONTRACT,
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
        errors.append("DetectionBus event must not be claimed in publish-only prototype")
    if int(result.detection_bus_v2.get("acked_event_count", 0) or 0) != 0:
        errors.append("DetectionBus event must not be acked in publish-only prototype")
    if not bool(monitor_output.get("event_found", False)):
        errors.append("legacy Monitor path did not consume watcher event")
    if not target:
        errors.append("legacy ActionTarget path did not produce target")
    if not input_result or str(input_result.get("backend", "")) != "dry_run":
        errors.append("legacy input path must remain dry_run")
    if str(envelope_payload.get("matched_template", "")) != _EXPECTED_TEMPLATE:
        errors.append("DetectionBus matched_template must preserve selected candidate identity")
    if int(envelope_payload.get("candidate_count", 0) or 0) < 2:
        errors.append("DetectionBus candidate list was not preserved")

    return {
        "schema_version": DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_SCHEMA,
        "contract": DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_CONTRACT,
        "parity_contract": DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PARITY_CONTRACT,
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
        "selected_template": str(envelope_payload.get("matched_template", "")),
        "selected_index": int(envelope_payload.get("matched_index", -1) if envelope_payload.get("matched_index") is not None else -1),
        "selection_mode": str(envelope_payload.get("selection_mode", "")),
        "candidate_count": int(envelope_payload.get("candidate_count", 0) or 0),
        "legacy_monitor_event_found": bool(monitor_output.get("event_found", False)),
        "legacy_action_target": dict(target),
        "legacy_input_result": dict(input_result),
        "runtime_integration_enabled": True,
        "feature_flag_default": False,
        "publish_requires_explicit_detection_bus": True,
        "watcher_multi_template_publish_enabled": True,
        "legacy_event_authoritative": True,
        "monitor_consumes_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "errors": errors,
        "boundary": [
            "watcher.multi_template_match is dual-written to DetectionBus v2 while the existing EventBus remains authoritative.",
            "Selected template identity, index, strategy, priority and candidate summaries are preserved in the DetectionBus envelope.",
            "DetectionBus query/claim/ack and controlled routing are not enabled for this new producer in V4.31.0.",
            "Monitor, ActionTarget and input continue to consume only the legacy watcher_result path.",
            "No RuntimePlan schema change and no real input dispatch.",
        ],
    }


def check_detection_bus_watcher_multi_template_publish(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_CONTRACT:
        errors.append("contract mismatch")
    if not bool(payload.get("runtime_integration_enabled", False)):
        errors.append("runtime integration must be enabled")
    if not bool(payload.get("watcher_multi_template_publish_enabled", False)):
        errors.append("watcher multi-template publish must be enabled")
    if payload.get("feature_flag_default") is not False:
        errors.append("watcher DetectionBus publish must remain default-off")
    if not bool(payload.get("publish_requires_explicit_detection_bus", False)):
        errors.append("watcher publish must require an explicitly supplied DetectionBus")
    if not bool(payload.get("legacy_event_authoritative", False)):
        errors.append("legacy event path must remain authoritative")
    if bool(payload.get("monitor_consumes_detection_bus", True)):
        errors.append("Monitor must not consume the new producer through DetectionBus in V4.31.0")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus in V4.31.0")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must be false")
    return list(dict.fromkeys(errors))


def render_detection_bus_watcher_multi_template_publish(payload: dict[str, Any]) -> str:
    legacy = _dict(payload.get("legacy_event"))
    event = _dict(payload.get("detection_bus_event"))
    parity = _dict(payload.get("dual_write_parity"))
    event_payload = _dict(event.get("payload"))
    point = _dict(event_payload.get("point"))
    lines = [
        "DetectionBus Watcher Multi-template Publish Prototype",
        "=====================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Parity: {payload.get('parity_contract')}",
        f"OK: {payload.get('ok')}",
        f"Feature flag default: {payload.get('feature_flag_default')}",
        f"Explicit DetectionBus required: {payload.get('publish_requires_explicit_detection_bus')}",
        f"Legacy authoritative: {payload.get('legacy_event_authoritative')}",
        f"Monitor consumes DetectionBus: {payload.get('monitor_consumes_detection_bus')}",
        f"ActionTarget consumes DetectionBus: {payload.get('action_target_consumes_detection_bus')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Dual write:",
        f"  legacy_event_id={legacy.get('event_id')} detection_bus_event_id={event.get('event_id')}",
        f"  source={event.get('source')} node={event.get('source_node')} op={event.get('source_op')}",
        f"  selected_template={event_payload.get('matched_template')} index={event_payload.get('matched_index')}",
        f"  selection_mode={event_payload.get('selection_mode')} priority={event_payload.get('template_priority')}",
        f"  candidates={event_payload.get('candidate_count')} point=({point.get('x')},{point.get('y')})",
        "",
        "Parity checks:",
        f"  matched={parity.get('matched')} passed={parity.get('passed')}/{parity.get('total')}",
        f"  failed_fields={parity.get('failed_fields')}",
        "",
        "Legacy route:",
        f"  monitor_event_found={payload.get('legacy_monitor_event_found')}",
        f"  action_target_exists={bool(payload.get('legacy_action_target'))}",
        f"  input_backend={_dict(payload.get('legacy_input_result')).get('backend', '-')}",
    ]
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_watcher_multi_template_publish(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_JSON
    txt_path = out / DETECTION_BUS_WATCHER_MULTI_TEMPLATE_PUBLISH_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_watcher_multi_template_publish(payload), encoding="utf-8")
    return json_path, txt_path
