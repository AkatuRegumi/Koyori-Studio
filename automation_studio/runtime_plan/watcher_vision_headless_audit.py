from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capture_contract import capture_provider_for_node
from .models import RuntimeNode, RuntimePlan

WATCHER_VISION_HEADLESS_AUDIT_SCHEMA = "watcher_monitor_vision_headless_preflight_audit_v0_1"
WATCHER_VISION_HEADLESS_PREFLIGHT_CONTRACT = "watcher_monitor_vision_headless_preflight_v0_1"
WATCHER_VISION_HEADLESS_JSON = "watcher_vision_headless_audit.json"
WATCHER_VISION_HEADLESS_TXT = "watcher_vision_headless_audit.txt"

WATCHER_VISION_OPS = {
    "watcher_template_match",
    "watcher_multi_template_match",
    "watcher_color_match",
    "watcher_multi_color_match",
}

MONITOR_OPS = {
    "monitor_poll_once",
    "monitor_wait_event",
}

TARGET_WATCHER_OPS = {
    "target_from_watcher_event",
}

_UPGRADED_PROBE_PARITY: dict[str, dict[str, Any]] = {
    "watcher_template_match": {
        "family": "template_match",
        "upgraded_probe_op": "template_match",
        "success_contract": "headless_template_action_target_project_dry_run_v0_1",
        "safety_contract": "headless_template_action_target_miss_safety_v0_1",
        "coordinate_contract": "screen_center_from_frame_region_offset_v0_1",
        "headless_route_available": True,
    },
    "watcher_multi_template_match": {
        "family": "multi_template_match",
        "upgraded_probe_op": "multi_template_match",
        "success_contract": "headless_multi_template_action_target_dry_run_v0_1",
        "safety_contract": "headless_multi_template_action_target_miss_safety_v0_1",
        "coordinate_contract": "screen_center_from_frame_region_offset_v0_1",
        "headless_route_available": True,
    },
    "watcher_color_match": {
        "family": "color_match",
        "upgraded_probe_op": "color_match",
        "success_contract": "headless_color_action_target_dry_run_v0_1",
        "safety_contract": "headless_color_action_target_miss_safety_v0_1",
        "coordinate_contract": "screen_point_from_frame_region_offset_v0_1",
        "headless_route_available": True,
    },
    "watcher_multi_color_match": {
        "family": "multi_color_match",
        "upgraded_probe_op": "multi_color_match",
        "success_contract": "headless_multi_color_action_target_dry_run_v0_1",
        "safety_contract": "headless_multi_color_action_target_miss_safety_v0_1",
        "coordinate_contract": "screen_anchor_point_from_color_point_set_region_offset_v0_1",
        "headless_route_available": True,
    },
}


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        return str(value)


def _binding_summary(node: RuntimeNode) -> dict[str, Any]:
    result: dict[str, Any] = {}
    bindings = getattr(node, "input_bindings", {})
    if not isinstance(bindings, dict):
        return result
    for port, binding in bindings.items():
        if isinstance(binding, list):
            result[str(port)] = [
                {
                    "source_node": str(getattr(item, "source_node", "") or ""),
                    "source_port": str(getattr(item, "source_port", "") or ""),
                    "source_type": str(getattr(item, "source_type", "") or ""),
                    "resource_id": str(getattr(item, "resource_id", "") or ""),
                }
                for item in binding
            ]
        else:
            result[str(port)] = {
                "source_node": str(getattr(binding, "source_node", "") or ""),
                "source_port": str(getattr(binding, "source_port", "") or ""),
                "source_type": str(getattr(binding, "source_type", "") or ""),
                "resource_id": str(getattr(binding, "resource_id", "") or ""),
            }
    return result


def _has_binding(node: RuntimeNode, port: str) -> bool:
    bindings = getattr(node, "input_bindings", {})
    if not isinstance(bindings, dict):
        return False
    value = bindings.get(port)
    if isinstance(value, list):
        return bool(value)
    return value is not None


def _resource_alignment(node: RuntimeNode) -> dict[str, Any]:
    op = str(getattr(node, "op", "") or "")
    if op == "watcher_template_match":
        return {"required": ["template"], "ok": _has_binding(node, "template"), "note": "template resource input required before headless routing"}
    if op == "watcher_multi_template_match":
        return {"required": ["templates"], "ok": _has_binding(node, "templates") or bool((getattr(node, "params", {}) or {}).get("templates")), "note": "templates resource input or inline templates required before headless routing"}
    if op == "watcher_color_match":
        return {"required": ["color_points"], "ok": _has_binding(node, "color_points"), "note": "single color watcher consumes resource.color_point_set color_points; first configured point is the watcher sample and node params remain fallback-only"}
    if op == "watcher_multi_color_match":
        return {"required": ["color_points"], "ok": _has_binding(node, "color_points"), "note": "color_point_set resource input required before headless routing"}
    return {"required": [], "ok": True, "note": ""}


def _watcher_item(plan: RuntimePlan, node: RuntimeNode) -> dict[str, Any]:
    op = str(getattr(node, "op", "") or "")
    parity = dict(_UPGRADED_PROBE_PARITY.get(op, {}))
    provider = capture_provider_for_node(plan, node)
    alignment = _resource_alignment(node)
    headless_frame_candidate = bool(provider.get("headless_frame_candidate", False))
    proposed_provider = str(provider.get("proposed_headless_provider", "") or "")
    route_candidate = bool(parity.get("headless_route_available")) and headless_frame_candidate and bool(alignment.get("ok", False))
    blockers: list[str] = []
    if not bool(parity.get("headless_route_available")):
        blockers.append("upgraded_probe_parity_missing")
    if not headless_frame_candidate:
        blockers.append("capture_provider_not_headless_candidate")
    if not bool(alignment.get("ok", False)):
        blockers.append("resource_input_alignment_incomplete")
    blockers.extend([
        "background_watcher_scheduler_not_migrated",
        "event_lifecycle_ttl_max_age_not_routed_for_watcher_vision",
        "monitor_consumption_kept_on_existing_recognition_result_path",
    ])
    return _jsonable({
        "schema_version": "watcher_vision_node_preflight_v0_1",
        "node_id": str(getattr(node, "id", "") or ""),
        "op": op,
        "watcher_name": str((getattr(node, "params", {}) or {}).get("watcher_name", getattr(node, "id", "")) or ""),
        "family": parity.get("family", ""),
        "upgraded_probe_op": parity.get("upgraded_probe_op", ""),
        "success_contract": parity.get("success_contract", ""),
        "safety_contract": parity.get("safety_contract", ""),
        "coordinate_contract": parity.get("coordinate_contract", ""),
        "capture_provider": provider,
        "resource_alignment": alignment,
        "bindings": _binding_summary(node),
        "headless_frame_candidate": headless_frame_candidate,
        "proposed_headless_provider": proposed_provider,
        "route_candidate": route_candidate,
        "runtime_routing_enabled": False,
        "blockers": blockers,
        "status": "preflight_ready_deferred" if route_candidate else "preflight_blocked_deferred",
    })


def _monitor_item(node: RuntimeNode) -> dict[str, Any]:
    return _jsonable({
        "schema_version": "monitor_consumer_preflight_v0_1",
        "node_id": str(getattr(node, "id", "") or ""),
        "op": str(getattr(node, "op", "") or ""),
        "monitor_name": str((getattr(node, "params", {}) or {}).get("monitor_name", getattr(node, "id", "")) or ""),
        "bindings": _binding_summary(node),
        "consumes_watcher_result": _has_binding(node, "watcher_result"),
        "vision_detector": False,
        "runtime_routing_enabled": False,
        "status": "consumer_path_existing_recognition_result_only",
    })


def analyze_watcher_monitor_vision_headless_preflight(
    plan: RuntimePlan,
    *,
    input_backend: str = "dry_run",
    source_run_path: str = "watcher_vision_headless_audit_cli",
    project_path: str = "",
) -> dict[str, Any]:
    watcher_nodes = [node for node in getattr(plan, "nodes", []) or [] if bool(getattr(node, "enabled", True)) and str(getattr(node, "op", "") or "") in WATCHER_VISION_OPS]
    monitor_nodes = [node for node in getattr(plan, "nodes", []) or [] if bool(getattr(node, "enabled", True)) and str(getattr(node, "op", "") or "") in MONITOR_OPS]
    target_nodes = [node for node in getattr(plan, "nodes", []) or [] if bool(getattr(node, "enabled", True)) and str(getattr(node, "op", "") or "") in TARGET_WATCHER_OPS]

    watcher_items = [_watcher_item(plan, node) for node in watcher_nodes]
    monitor_items = [_monitor_item(node) for node in monitor_nodes]
    target_items = [_jsonable({
        "node_id": str(getattr(node, "id", "") or ""),
        "op": str(getattr(node, "op", "") or ""),
        "bindings": _binding_summary(node),
        "status": "target_bridge_existing_watcher_event_path",
    }) for node in target_nodes]

    route_candidates = [item for item in watcher_items if bool(item.get("route_candidate", False))]
    blocked = [item for item in watcher_items if not bool(item.get("route_candidate", False))]
    families = sorted({str(item.get("family", "") or "") for item in watcher_items if item.get("family")})
    proposed = sorted({str(item.get("proposed_headless_provider", "") or "") for item in watcher_items if item.get("proposed_headless_provider")})

    return _jsonable({
        "schema_version": WATCHER_VISION_HEADLESS_AUDIT_SCHEMA,
        "contract": WATCHER_VISION_HEADLESS_PREFLIGHT_CONTRACT,
        "integration": WATCHER_VISION_HEADLESS_PREFLIGHT_CONTRACT,
        "ok": True,
        "project_name": str(getattr(plan, "project_name", "") or ""),
        "project_path": str(project_path or ""),
        "entry_node": str(getattr(plan, "entry_node", "") or ""),
        "source_run_path": str(source_run_path or ""),
        "input_backend": str(input_backend or "dry_run"),
        "watcher_vision_count": len(watcher_items),
        "monitor_count": len(monitor_items),
        "target_bridge_count": len(target_items),
        "route_candidate_count": len(route_candidates),
        "blocked_count": len(blocked),
        "runtime_routing_enabled": False,
        "families": families,
        "proposed_headless_providers": proposed,
        "watcher_items": watcher_items,
        "monitor_items": monitor_items,
        "target_items": target_items,
        "ready_nodes": [str(item.get("node_id")) for item in route_candidates],
        "blocked_nodes": [str(item.get("node_id")) for item in blocked],
        "boundary": [
            "V4.25.1 is audit/preflight only: no watcher vision runtime routing is enabled; watcher.color_match resource input is aligned but runtime routing remains deferred.",
            "Watcher vision nodes may reuse upgraded probe coordinate contracts later, but background scheduler/event lifecycle must be sealed first.",
            "Monitor nodes remain consumers of explicit RecognitionResult/WatcherResult data and are not migrated to DetectionBus in this version.",
            "No real mouse click, real input, bound-window headless capture, YOLO, OCR, or LLM migration is performed.",
        ],
    })


def check_watcher_monitor_vision_headless_preflight(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != WATCHER_VISION_HEADLESS_AUDIT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != WATCHER_VISION_HEADLESS_PREFLIGHT_CONTRACT:
        errors.append("contract mismatch")
    if bool(payload.get("runtime_routing_enabled", True)):
        errors.append("runtime_routing_enabled must remain False in preflight")
    if int(payload.get("watcher_vision_count", 0) or 0) <= 0:
        errors.append("watcher_vision_count must be positive")
    items = payload.get("watcher_items") if isinstance(payload.get("watcher_items"), list) else []
    if len(items) != int(payload.get("watcher_vision_count", -1) or -1):
        errors.append("watcher_items count mismatch")
    required_families = {"template_match", "multi_template_match", "color_match", "multi_color_match"}
    families = set(str(x) for x in payload.get("families", []) or [])
    missing = sorted(required_families - families)
    if missing:
        errors.append("missing watcher families: " + ",".join(missing))
    for item in items:
        if not isinstance(item, dict):
            errors.append("watcher item must be object")
            continue
        if item.get("runtime_routing_enabled") not in {False, 0}:
            errors.append(f"watcher item {item.get('node_id')} unexpectedly enables runtime routing")
        if not item.get("coordinate_contract"):
            errors.append(f"watcher item {item.get('node_id')} missing coordinate_contract")
        if "background_watcher_scheduler_not_migrated" not in (item.get("blockers") or []):
            errors.append(f"watcher item {item.get('node_id')} missing scheduler blocker")
    return errors


def render_watcher_monitor_vision_headless_preflight_text(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Watcher / Monitor Vision Headless Preflight v0.1",
        "===================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path') or payload.get('project_name') or '-'}",
        f"Watcher vision nodes: {payload.get('watcher_vision_count', 0)} ready={payload.get('route_candidate_count', 0)} blocked={payload.get('blocked_count', 0)}",
        f"Monitor nodes: {payload.get('monitor_count', 0)} target bridges={payload.get('target_bridge_count', 0)}",
        f"Families: {','.join(str(x) for x in payload.get('families', []) or []) or '-'}",
        f"Proposed headless providers: {','.join(str(x) for x in payload.get('proposed_headless_providers', []) or []) or '-'}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        "",
        "Watcher vision preflight:",
    ]
    for item in payload.get("watcher_items", []) or []:
        if not isinstance(item, dict):
            continue
        provider = item.get("capture_provider") if isinstance(item.get("capture_provider"), dict) else {}
        align = item.get("resource_alignment") if isinstance(item.get("resource_alignment"), dict) else {}
        lines.append(
            "  - "
            f"node={item.get('node_id')} op={item.get('op')} family={item.get('family')} "
            f"provider={provider.get('resolved_provider_id') or provider.get('provider_id') or '-'} "
            f"candidate={item.get('route_candidate')} resource_ok={align.get('ok')} "
            f"contract={item.get('coordinate_contract')} status={item.get('status')}"
        )
        if align.get("note"):
            lines.append(f"    · resource: {align.get('note')}")
        blockers = item.get("blockers") or []
        lines.append(f"    · blockers: {', '.join(str(x) for x in blockers) if blockers else '-'}")
    if not payload.get("watcher_items"):
        lines.append("  - none")
    lines.extend(["", "Monitor consumers:"])
    for item in payload.get("monitor_items", []) or []:
        if isinstance(item, dict):
            lines.append(f"  - node={item.get('node_id')} op={item.get('op')} consumes_watcher_result={item.get('consumes_watcher_result')} status={item.get('status')}")
    if not payload.get("monitor_items"):
        lines.append("  - none")
    lines.extend(["", "Boundary:"])
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_watcher_monitor_vision_headless_preflight_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / WATCHER_VISION_HEADLESS_JSON
    txt_path = out / WATCHER_VISION_HEADLESS_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_watcher_monitor_vision_headless_preflight_text(payload), encoding="utf-8")
    return {WATCHER_VISION_HEADLESS_JSON: json_path, WATCHER_VISION_HEADLESS_TXT: txt_path}
