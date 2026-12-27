from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import RuntimeNode, RuntimePlan
from .capture_contract import (
    CAPTURE_PROVIDER_AUDIT_SCHEMA,
    CAPTURE_PROVIDER_SPLIT_CONTRACT,
    HEADLESS_FRAME_SCHEMA,
    TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
    analyze_capture_provider_contract,
    capture_provider_for_node,
    render_capture_provider_audit_text,
    write_capture_provider_audit,
)
from .headless_template_adapter import (
    HEADLESS_TEMPLATE_CANDIDATES_JSON,
    HEADLESS_TEMPLATE_CANDIDATES_TXT,
    HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA,
    HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA,
    TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
    analyze_headless_template_node_adapter,
    check_headless_template_node_adapter_report,
    render_headless_template_candidates_text,
    write_headless_template_candidates_report,
)
from .headless_template_runtime import (
    GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
    GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA,
    analyze_gated_headless_template_runtime_routing,
)

RUNTIME_SERVICE_REQUIREMENT_SCHEMA = "runtime_service_requirement_audit_v0_1"
WORKER_BOUNDARY_CONTRACT = "capture_vision_worker_boundary_contract_v0_1"
WORKER_ELIGIBILITY_SCHEMA = "worker_eligibility_analysis_v0_1"

DEFAULT_REQUIREMENT_DIR = "runs/latest"
SERVICE_REQUIREMENT_JSON = "runtime_service_requirements.json"
SERVICE_REQUIREMENT_TXT = "runtime_service_requirements.txt"
CAPTURE_PROVIDER_JSON = "capture_provider_audit.json"
CAPTURE_PROVIDER_TXT = "capture_provider_audit.txt"

VISION_PROBE_OPS: set[str] = {
    "template_match",
    "wait_template_match",
    "color_match",
    "wait_color_match",
    "multi_color_match",
    "wait_multi_color_match",
    "multi_template_match",
    "wait_multi_template_match",
    "ocr_read",
    "yolo_detect",
}

OCR_PROBE_OPS: set[str] = {"ocr_read", "watcher_ocr_text"}
YOLO_PROBE_OPS: set[str] = {"yolo_detect", "watcher_yolo_detect"}

WATCHER_VISION_OPS: set[str] = {
    "watcher_template_match",
    "watcher_multi_template_match",
    "watcher_color_match",
    "watcher_multi_color_match",
    "watcher_ocr_text",
    "watcher_yolo_detect",
}

INPUT_ACTION_OPS: set[str] = {
    "key_press",
    "key_down",
    "key_up",
    "mouse_move",
    "mouse_click",
    "click_target",
    "move_to_target",
    "click_target_adv",
    "double_click_target",
    "press_target",
    "drag_target",
    "scroll_target",
    "hotkey",
    "key_sequence",
    "type_text",
    "external_capability_invoke",
}

BOUND_WINDOW_OPS: set[str] = {
    "target_convert_space",
}

FOREGROUND_BACKENDS: set[str] = {
    "foreground_pyautogui",
    "activate_foreground_pyautogui",
    "bound_foreground_pyautogui",
}

TARGETED_OS_BACKENDS: set[str] = {"targeted_win32_message", "windows_ui_automation"}
REAL_INPUT_BACKENDS: set[str] = FOREGROUND_BACKENDS | TARGETED_OS_BACKENDS | {"pyautogui", "external_native_capability"}


@dataclass(frozen=True)
class ServiceRequirementIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class ServiceRequirementCheckReport:
    issues: list[ServiceRequirementIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ServiceRequirementIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[ServiceRequirementIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(ServiceRequirementIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(ServiceRequirementIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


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


def _backend(value: str | None) -> str:
    return str(value or "dry_run")


def _node_requirement(node: RuntimeNode, *, input_backend: str, plan: RuntimePlan | None = None) -> dict[str, Any]:
    op = str(getattr(node, "op", "") or "")
    enabled = bool(getattr(node, "enabled", True))
    backend = _backend(input_backend)
    reasons: list[str] = []
    services: set[str] = set()

    requires_ui_vision_probe = enabled and op in VISION_PROBE_OPS
    requires_ocr_backend = enabled and op in OCR_PROBE_OPS
    requires_yolo_backend = enabled and op in YOLO_PROBE_OPS
    requires_watcher_vision_probe = enabled and op in WATCHER_VISION_OPS
    requires_qt_capture_service = bool(requires_ui_vision_probe or requires_watcher_vision_probe)
    requires_qpixmap_preview = bool(requires_ui_vision_probe or requires_watcher_vision_probe)
    capture_provider = capture_provider_for_node(plan, node) if (requires_ui_vision_probe or requires_watcher_vision_probe) else {}
    current_capture_path_worker_safe = bool(capture_provider.get("current_capture_path_worker_safe", True)) if capture_provider else True
    headless_frame_candidate = bool(capture_provider.get("headless_frame_candidate", False)) if capture_provider else False
    headless_template_probe_candidate = bool(
        op in {"template_match", "wait_template_match"}
        and headless_frame_candidate
        and str(capture_provider.get("proposed_headless_provider", "") or "") == "screen_mss_headless"
    ) if capture_provider else False
    is_input_action = enabled and op in INPUT_ACTION_OPS
    requires_real_input_backend = bool(is_input_action and backend != "dry_run")
    requires_foreground_window_binding = bool(is_input_action and backend in FOREGROUND_BACKENDS)
    requires_bound_window_context = bool(
        enabled and (backend in {"bound_foreground_pyautogui", "targeted_win32_message", "windows_ui_automation"} or op in BOUND_WINDOW_OPS)
    )
    safe_dry_run_only = bool(is_input_action and backend == "dry_run")

    if requires_ui_vision_probe:
        services.update({"ui_vision_probe", "qt_capture_service", "qpixmap_preview", "current_qpixmap_capture_surface"})
        if capture_provider:
            services.add(f"capture_provider:{capture_provider.get('resolved_provider_id', capture_provider.get('provider_id', 'unknown'))}")
            if headless_frame_candidate:
                services.add("headless_frame_candidate")
            if headless_template_probe_candidate:
                services.add("headless_template_probe_candidate")
            if not current_capture_path_worker_safe:
                services.add("current_capture_path_not_worker_safe")
        reasons.append(f"requires_ui_vision_probe:{op}")
    if requires_ocr_backend:
        services.update({"ocr_backend", "ocr_runtime_foundation", "explicit_region_resource"})
        reasons.append(f"requires_ocr_backend:{op}")
    if requires_yolo_backend:
        services.update({"yolo_backend", "yolo_runtime_foundation", "explicit_yolo_model_resource"})
        if node.input_bindings.get("region") is not None:
            services.add("explicit_region_resource")
        reasons.append(f"requires_yolo_backend:{op}")
    if requires_watcher_vision_probe:
        services.update({"watcher_vision_probe", "qt_capture_service", "qpixmap_preview", "watcher_scheduler_boundary", "current_qpixmap_capture_surface"})
        if capture_provider:
            services.add(f"capture_provider:{capture_provider.get('resolved_provider_id', capture_provider.get('provider_id', 'unknown'))}")
            if headless_frame_candidate:
                services.add("headless_frame_candidate")
            if headless_template_probe_candidate:
                services.add("headless_template_probe_candidate")
            if not current_capture_path_worker_safe:
                services.add("current_capture_path_not_worker_safe")
        reasons.append(f"requires_watcher_vision_probe:{op}")
    if requires_real_input_backend:
        services.add("real_input_backend")
        reasons.append(f"requires_real_input_backend:{backend}")
    if requires_foreground_window_binding:
        services.add("foreground_window_binding")
        reasons.append(f"requires_foreground_window_binding:{backend}")
    if requires_bound_window_context:
        services.add("bound_window_context")
        if backend in {"bound_foreground_pyautogui", "targeted_win32_message", "windows_ui_automation"}:
            reasons.append(f"requires_bound_window_context:{backend}")
        if backend == "targeted_win32_message":
            services.add("targeted_os_window_message")
            reasons.append("requires_targeted_os_window_message:targeted_win32_message")
        if backend == "windows_ui_automation":
            services.add("targeted_os_ui_automation")
            reasons.append("requires_targeted_os_ui_automation:windows_ui_automation")

    blocks_worker = bool(reasons)
    return _jsonable(
        {
            "schema_version": "runtime_node_service_requirement_v0_1",
            "node_id": getattr(node, "id", ""),
            "op": op,
            "task_type": getattr(node, "task_type", ""),
            "spec": getattr(node, "spec", ""),
            "enabled": enabled,
            "input_backend": backend,
            "requires_ui_vision_probe": requires_ui_vision_probe,
            "requires_watcher_vision_probe": requires_watcher_vision_probe,
            "requires_ocr_backend": requires_ocr_backend,
            "ocr_runtime_contract": "ocr_runtime_foundation_v0_1" if requires_ocr_backend else "",
            "requires_yolo_backend": requires_yolo_backend,
            "yolo_runtime_contract": "yolo_runtime_foundation_v0_1" if requires_yolo_backend else "",
            "requires_qt_capture_service": requires_qt_capture_service,
            "requires_qpixmap_preview": requires_qpixmap_preview,
            "requires_real_input_backend": requires_real_input_backend,
            "capture_provider": capture_provider,
            "current_capture_path_worker_safe": current_capture_path_worker_safe,
            "headless_frame_candidate": headless_frame_candidate,
            "headless_template_probe_candidate": headless_template_probe_candidate,
            "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE if headless_template_probe_candidate else "",
            "requires_foreground_window_binding": requires_foreground_window_binding,
            "requires_bound_window_context": requires_bound_window_context,
            "safe_dry_run_only": safe_dry_run_only,
            "required_services": sorted(services),
            "blocks_worker": blocks_worker,
            "blocking_reasons": reasons,
        }
    )


def analyze_runtime_service_requirements(
    plan: RuntimePlan,
    *,
    input_backend: str = "dry_run",
    main_run: bool = True,
    source_run_path: str = "run_runtime_plan",
    project_root: str | Path | None = None,
    allow_headless_template_runtime_routing: bool = False,
    require_real_headless_capture_provider: bool = True,
) -> dict[str, Any]:
    """Analyze service dependencies before routing a RuntimePlan to Worker.

    V4.20.0 Capture / Vision Worker Boundary Contract v0.1 does not move real
    screenshot, QPixmap, foreground input, YOLO or OCR work into a background
    thread.  It produces a conservative, structured contract explaining why a
    plan is Worker-eligible or why it must stay on the synchronous UI path.
    """

    backend = _backend(input_backend)
    node_requirements = [_node_requirement(node, input_backend=backend, plan=plan) for node in getattr(plan, "nodes", [])]
    enabled_requirements = [item for item in node_requirements if bool(item.get("enabled", True))]
    blocking = [item for item in enabled_requirements if bool(item.get("blocks_worker", False))]

    global_reasons: list[str] = []
    if not main_run:
        global_reasons.append("not_primary_ui_run")
    if backend != "dry_run":
        global_reasons.append(f"real_or_non_dry_input_backend:{backend}")

    node_reasons: list[str] = []
    for item in blocking:
        for reason in item.get("blocking_reasons", []) or []:
            if reason not in node_reasons:
                node_reasons.append(str(reason))

    unsafe_reasons = [*global_reasons, *node_reasons]
    required_services = sorted({str(service) for item in enabled_requirements for service in (item.get("required_services", []) or [])})
    service_counts = {service: 0 for service in required_services}
    for item in enabled_requirements:
        for service in item.get("required_services", []) or []:
            service_counts[str(service)] = service_counts.get(str(service), 0) + 1

    safe = not unsafe_reasons
    fallback_reason = ";".join(unsafe_reasons)
    capture_provider_audit = analyze_capture_provider_contract(
        plan,
        service_audit={
            "node_requirements": node_requirements,
            "project_name": getattr(plan, "project_name", ""),
            "entry_node": getattr(plan, "entry_node", ""),
        },
        input_backend=backend,
        source_run_path=source_run_path,
    )
    headless_template_adapter = analyze_headless_template_node_adapter(
        plan,
        project_root=project_root,
        source_run_path=source_run_path,
    )
    capture_provider_audit["headless_template_node_adapter"] = headless_template_adapter
    capture_provider_audit["headless_template_node_adapter_schema"] = HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA
    capture_provider_audit["headless_template_probe_request_schema"] = HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA
    capture_provider_audit["headless_template_request_ready_nodes"] = list(headless_template_adapter.get("request_ready_nodes", []) or [])
    capture_provider_audit["headless_template_request_ready_count"] = int(headless_template_adapter.get("request_ready_count", 0) or 0)
    capture_provider_audit["headless_template_blocked_nodes"] = list(headless_template_adapter.get("blocked_nodes", []) or [])
    capture_provider_audit["headless_template_blocked_count"] = int(headless_template_adapter.get("blocked_count", 0) or 0)
    base_service_audit = {
        "node_requirements": node_requirements,
        "blocking_node_requirements": blocking,
        "project_name": getattr(plan, "project_name", ""),
        "entry_node": getattr(plan, "entry_node", ""),
    }
    gated_headless_template_routing = analyze_gated_headless_template_runtime_routing(
        plan,
        project_root=project_root,
        input_backend=backend,
        main_run=bool(main_run),
        service_audit=base_service_audit,
        require_real_capture_provider=bool(require_real_headless_capture_provider),
        source_run_path=source_run_path,
    )
    capture_provider_audit["gated_headless_template_runtime_routing"] = gated_headless_template_routing
    capture_provider_audit["gated_headless_template_runtime_routing_contract"] = GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING
    if bool(allow_headless_template_runtime_routing) and bool(gated_headless_template_routing.get("routing_enabled", False)):
        safe = True
        fallback_reason = ""
        unsafe_reasons = []
    return _jsonable(
        {
            "schema_version": RUNTIME_SERVICE_REQUIREMENT_SCHEMA,
            "worker_eligibility_schema": WORKER_ELIGIBILITY_SCHEMA,
            "worker_boundary_contract": WORKER_BOUNDARY_CONTRACT,
            "capture_provider_audit_schema": CAPTURE_PROVIDER_AUDIT_SCHEMA,
            "capture_provider_split_contract": CAPTURE_PROVIDER_SPLIT_CONTRACT,
            "headless_frame_schema": HEADLESS_FRAME_SCHEMA,
            "policy": "dry_run_main_run_without_ui_vision_probe_real_input_or_qt_capture",
            "project_name": getattr(plan, "project_name", ""),
            "entry_node": getattr(plan, "entry_node", ""),
            "source_run_path": str(source_run_path or ""),
            "input_backend": backend,
            "main_run": bool(main_run),
            "node_count": len(getattr(plan, "nodes", []) or []),
            "enabled_node_count": len(enabled_requirements),
            "required_services": required_services,
            "service_counts": service_counts,
            "worker_eligible": safe,
            "safe_for_worker": safe,
            "safe": safe,
            "fallback_reason": fallback_reason,
            "unsafe_reasons": unsafe_reasons,
            "blocking_node_count": len(blocking),
            "blocking_nodes": [item.get("node_id", "") for item in blocking],
            "blocking_node_requirements": blocking,
            "node_requirements": node_requirements,
            "capture_provider_audit": capture_provider_audit,
            "capture_provider_current_worker_safe": bool(capture_provider_audit.get("current_capture_path_worker_safe", True)),
            "capture_provider_blocking_nodes": list(capture_provider_audit.get("blocking_nodes", []) or []),
            "capture_provider_headless_candidates": list(capture_provider_audit.get("headless_candidate_nodes", []) or []),
            "headless_template_probe_prototype": TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE,
            "headless_template_probe_candidate_nodes": list(capture_provider_audit.get("headless_template_probe_candidate_nodes", []) or []),
            "headless_template_probe_candidate_count": int(capture_provider_audit.get("headless_template_probe_candidate_count", 0) or 0),
            "headless_template_node_adapter_schema": HEADLESS_TEMPLATE_NODE_ADAPTER_SCHEMA,
            "headless_template_probe_request_schema": HEADLESS_TEMPLATE_PROBE_REQUEST_SCHEMA,
            "template_match_headless_node_adapter": TEMPLATE_MATCH_HEADLESS_NODE_ADAPTER,
            "headless_template_request_ready_nodes": list(headless_template_adapter.get("request_ready_nodes", []) or []),
            "headless_template_request_ready_count": int(headless_template_adapter.get("request_ready_count", 0) or 0),
            "headless_template_blocked_nodes": list(headless_template_adapter.get("blocked_nodes", []) or []),
            "headless_template_blocked_count": int(headless_template_adapter.get("blocked_count", 0) or 0),
            "headless_template_node_adapter": headless_template_adapter,
            "gated_headless_template_runtime_routing": gated_headless_template_routing,
            "gated_headless_template_runtime_routing_contract": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "gated_headless_template_runtime_report_schema": GATED_HEADLESS_TEMPLATE_RUNTIME_REPORT_SCHEMA,
            "headless_template_runtime_route_enabled": bool(gated_headless_template_routing.get("routing_enabled", False)),
            "worker_eligible_via_headless_template": bool(gated_headless_template_routing.get("worker_eligible_via_headless_template", False)),
            "boundary": [
                "V4.20.3 adds TemplateMatch Headless Node Adapter request reports without routing normal template_match into Worker.",
                "V4.20.2 adds TemplateMatch Headless Probe Prototype markers without routing normal template_match into Worker.",
                "V4.20.1 adds Capture Provider Split / Headless Frame Contract on top of the V4.20.0 service requirement audit.",
                "V4.20.0 only audits capture/vision/input service requirements before Worker routing.",
                "Real screenshot and Qt CaptureService execution remain on synchronous UI/service paths.",
                "QPixmap-backed preview/probe surfaces remain on the GUI thread.",
                "Real foreground input remains on the synchronous UI path with explicit user confirmation.",
                "YOLO/OCR workerization and background Watcher scheduler are still deferred.",
                "RuntimePlan and Runner semantics are unchanged by this contract.",
            ],
        }
    )


def render_runtime_service_requirements_text(audit: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Runtime Service Requirement Audit v0.1",
        "========================================================",
        f"Schema: {audit.get('schema_version', '')}",
        f"Boundary: {audit.get('worker_boundary_contract', '')}",
        f"Project: {audit.get('project_name', '')}",
        f"Entry: {audit.get('entry_node', '')}",
        f"Source run path: {audit.get('source_run_path', '') or '-'}",
        f"Input backend: {audit.get('input_backend', '')}",
        f"Main run: {audit.get('main_run')}",
        f"Worker eligible: {audit.get('worker_eligible')}",
        f"Fallback reason: {audit.get('fallback_reason') or '-'}",
        f"Nodes: enabled={audit.get('enabled_node_count', 0)} total={audit.get('node_count', 0)} blocking={audit.get('blocking_node_count', 0)}",
        f"Capture provider contract: {audit.get('capture_provider_split_contract') or '-'}",
        f"Headless frame schema: {audit.get('headless_frame_schema') or '-'}",
        f"Headless template probe: {audit.get('headless_template_probe_prototype') or '-'} candidates={','.join(str(x) for x in audit.get('headless_template_probe_candidate_nodes', []) or []) or '-'}",
        f"Headless node adapter: {audit.get('template_match_headless_node_adapter') or '-'} request_schema={audit.get('headless_template_probe_request_schema') or '-'} ready={','.join(str(x) for x in audit.get('headless_template_request_ready_nodes', []) or []) or '-'} blocked={','.join(str(x) for x in audit.get('headless_template_blocked_nodes', []) or []) or '-'}",
        f"Gated headless runtime routing: {audit.get('gated_headless_template_runtime_routing_contract') or '-'} enabled={(audit.get('gated_headless_template_runtime_routing', {}) if isinstance(audit.get('gated_headless_template_runtime_routing'), dict) else {}).get('routing_enabled', False)} nodes={','.join(str(x) for x in ((audit.get('gated_headless_template_runtime_routing', {}) if isinstance(audit.get('gated_headless_template_runtime_routing'), dict) else {}).get('route_nodes', []) or [])) or '-'} fallback={(audit.get('gated_headless_template_runtime_routing', {}) if isinstance(audit.get('gated_headless_template_runtime_routing'), dict) else {}).get('fallback_reason', '') or '-'}",
        f"Current capture path worker-safe: {audit.get('capture_provider_current_worker_safe')}",
        f"Capture provider blocking nodes: {','.join(str(x) for x in audit.get('capture_provider_blocking_nodes', []) or []) or '-'}",
        "",
        "Required services:",
    ]
    services = audit.get("required_services", []) if isinstance(audit.get("required_services"), list) else []
    counts = audit.get("service_counts", {}) if isinstance(audit.get("service_counts"), dict) else {}
    if services:
        for service in services:
            lines.append(f"  - {service}: {counts.get(service, 0)}")
    else:
        lines.append("  - none")
    lines.extend(["", "Blocking nodes:"])
    blocking = audit.get("blocking_node_requirements", []) if isinstance(audit.get("blocking_node_requirements"), list) else []
    if blocking:
        for item in blocking:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"  - {item.get('node_id')} op={item.get('op')} services={','.join(str(s) for s in item.get('required_services', []) or []) or '-'} reasons={';'.join(str(r) for r in item.get('blocking_reasons', []) or []) or '-'}"
            )
    else:
        lines.append("  - none")
    capture_audit = audit.get("capture_provider_audit") if isinstance(audit.get("capture_provider_audit"), dict) else {}
    if capture_audit:
        lines.extend(["", "Capture Provider / Headless Frame:"])
        lines.append(f"  - contract: {capture_audit.get('capture_provider_split_contract', '-')}")
        lines.append(f"  - current_worker_safe: {capture_audit.get('current_capture_path_worker_safe')}")
        lines.append(f"  - current_surfaces: {','.join(str(x) for x in capture_audit.get('required_current_surfaces', []) or []) or '-'}")
        lines.append(f"  - proposed_headless: {','.join(str(x) for x in capture_audit.get('proposed_headless_providers', []) or []) or '-'}")
        adapter = capture_audit.get("headless_template_node_adapter") if isinstance(capture_audit.get("headless_template_node_adapter"), dict) else {}
        if adapter:
            lines.append(f"  - headless_node_adapter: {adapter.get('adapter', '-')} request_schema={adapter.get('request_schema', '-')} ready={','.join(str(x) for x in adapter.get('request_ready_nodes', []) or []) or '-'} blocked={','.join(str(x) for x in adapter.get('blocked_nodes', []) or []) or '-'}")
        routing = capture_audit.get("gated_headless_template_runtime_routing") if isinstance(capture_audit.get("gated_headless_template_runtime_routing"), dict) else {}
        if routing:
            lines.append(f"  - gated_headless_runtime: {routing.get('contract', '-')} enabled={routing.get('routing_enabled')} route_nodes={','.join(str(x) for x in routing.get('route_nodes', []) or []) or '-'} fallback={routing.get('fallback_reason') or '-'}")
        for item in (capture_audit.get("provider_items", []) or [])[:8]:
            if isinstance(item, dict):
                cap = item.get("capture_source") if isinstance(item.get("capture_source"), dict) else {}
                lines.append(f"    · node={item.get('node_id')} source={cap.get('source') or '-'} provider={item.get('resolved_provider_id') or item.get('provider_id')} surface={item.get('current_frame_surface')} headless_candidate={item.get('headless_frame_candidate')}")
    lines.extend(["", "Boundary:"])
    for item in audit.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_runtime_service_requirements(
    audit: dict[str, Any], *, output_dir: str | Path = DEFAULT_REQUIREMENT_DIR
) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / SERVICE_REQUIREMENT_JSON
    txt_path = out / SERVICE_REQUIREMENT_TXT
    json_path.write_text(json.dumps(_jsonable(audit), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_runtime_service_requirements_text(audit), encoding="utf-8")
    result_paths = {SERVICE_REQUIREMENT_JSON: json_path, SERVICE_REQUIREMENT_TXT: txt_path}
    capture_audit = audit.get("capture_provider_audit") if isinstance(audit.get("capture_provider_audit"), dict) else {}
    if capture_audit:
        result_paths.update(write_capture_provider_audit(capture_audit, output_dir=out))
        adapter = capture_audit.get("headless_template_node_adapter") if isinstance(capture_audit.get("headless_template_node_adapter"), dict) else {}
        if adapter:
            result_paths.update(write_headless_template_candidates_report(adapter, output_dir=out))
    return result_paths


def check_runtime_service_requirement_audit(audit: dict[str, Any], *, path: str | Path = "") -> ServiceRequirementCheckReport:
    report = ServiceRequirementCheckReport()
    if audit.get("schema_version") != RUNTIME_SERVICE_REQUIREMENT_SCHEMA:
        report.error("SERVICE_REQUIREMENT_SCHEMA_MISMATCH", f"expected {RUNTIME_SERVICE_REQUIREMENT_SCHEMA!r}", path)
    if audit.get("worker_boundary_contract") != WORKER_BOUNDARY_CONTRACT:
        report.error("WORKER_BOUNDARY_CONTRACT_MISSING", f"expected {WORKER_BOUNDARY_CONTRACT!r}", path)
    for key in ("worker_eligible", "safe_for_worker", "unsafe_reasons", "fallback_reason", "node_requirements", "blocking_nodes", "required_services", "service_counts", "capture_provider_audit", "capture_provider_split_contract", "headless_frame_schema", "headless_template_node_adapter_schema", "headless_template_probe_request_schema", "headless_template_node_adapter", "gated_headless_template_runtime_routing", "gated_headless_template_runtime_routing_contract"):
        if key not in audit:
            report.error("SERVICE_REQUIREMENT_FIELD_MISSING", f"audit missing {key!r}", path)
    if not isinstance(audit.get("node_requirements"), list):
        report.error("SERVICE_REQUIREMENT_NODES_INVALID", "node_requirements must be a list", path)
    else:
        for index, item in enumerate(audit.get("node_requirements", [])):
            if not isinstance(item, dict):
                report.error("SERVICE_REQUIREMENT_NODE_INVALID", "node requirement must be an object", f"{path}#node_requirements[{index}]")
                continue
            for key in ("node_id", "op", "required_services", "blocks_worker", "blocking_reasons", "current_capture_path_worker_safe", "headless_frame_candidate", "headless_template_probe_candidate"):
                if key not in item:
                    report.error("SERVICE_REQUIREMENT_NODE_FIELD_MISSING", f"node requirement missing {key!r}", f"{path}#node_requirements[{index}]")
    capture_audit = audit.get("capture_provider_audit")
    if not isinstance(capture_audit, dict):
        report.error("CAPTURE_PROVIDER_AUDIT_MISSING", "capture_provider_audit must be an object", path)
    else:
        if capture_audit.get("schema_version") != CAPTURE_PROVIDER_AUDIT_SCHEMA:
            report.error("CAPTURE_PROVIDER_AUDIT_SCHEMA_MISMATCH", f"expected {CAPTURE_PROVIDER_AUDIT_SCHEMA!r}", path)
        if capture_audit.get("capture_provider_split_contract") != CAPTURE_PROVIDER_SPLIT_CONTRACT:
            report.error("CAPTURE_PROVIDER_SPLIT_CONTRACT_MISSING", f"expected {CAPTURE_PROVIDER_SPLIT_CONTRACT!r}", path)
        if capture_audit.get("headless_frame_schema") != HEADLESS_FRAME_SCHEMA:
            report.error("HEADLESS_FRAME_SCHEMA_MISSING", f"expected {HEADLESS_FRAME_SCHEMA!r}", path)
        if capture_audit.get("headless_template_probe_prototype") != TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE:
            report.error("HEADLESS_TEMPLATE_PROBE_PROTOTYPE_MISSING", f"expected {TEMPLATE_MATCH_HEADLESS_PROBE_PROTOTYPE!r}", path)
        if not isinstance(capture_audit.get("provider_items", []), list):
            report.error("CAPTURE_PROVIDER_ITEMS_INVALID", "capture_provider_audit.provider_items must be a list", path)
        adapter = capture_audit.get("headless_template_node_adapter")
        if not isinstance(adapter, dict):
            report.error("HEADLESS_TEMPLATE_NODE_ADAPTER_MISSING", "capture_provider_audit.headless_template_node_adapter must be an object", path)
        else:
            for error in check_headless_template_node_adapter_report(adapter):
                report.error("HEADLESS_TEMPLATE_NODE_ADAPTER_INVALID", error, path)
    return report


def load_runtime_service_requirement_audit(path: str | Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("runtime service requirement audit root must be an object")
    return value
