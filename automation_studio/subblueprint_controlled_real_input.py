from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import BlueprintV2Edge, BlueprintV2Node, Position
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.controlled_real_input import (
    CONTROLLED_CONFIRMATION_PHRASE,
    CONTROLLED_REAL_INPUT_CONTRACT,
    dispatch_controlled_real_click,
)
from automation_studio.runtime_plan.models import RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.run_control import RunControl, create_run_control
from automation_studio.runtime_plan.runner import (
    InputExecutor,
    RuntimeInputResult,
    RuntimeRunResult,
    run_minimal_runtime_plan,
)
from automation_studio.subblueprint_controlled_runner import compile_controlled_subblueprint_project
from automation_studio.subblueprint_cross_document_debug import attach_subblueprint_cross_document_debug
from automation_studio.subblueprint_limited_runtime_candidate import (
    SubBlueprintLimitedRuntimeAudit,
    audit_subblueprint_limited_runtime_graph,
)
from automation_studio.subblueprint_recursive_dry_run import (
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    run_subblueprint_recursive_dry_run,
)
from automation_studio.subblueprint_watcher_monitor_limited_enablement import (
    SUBBLUEPRINT_WATCHER_MONITOR_SAFE_OPS,
    SUBBLUEPRINT_WATCHER_MONITOR_SAFE_SPECS,
    create_subblueprint_watcher_monitor_limited_demo,
)

SUBBLUEPRINT_CONTROLLED_REAL_INPUT_CONTRACT = (
    "subblueprint_controlled_real_input_across_boundary_v0_1"
)
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_ENABLED = True
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_DEFAULT_ON = False
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_REAL_PROBE_ENABLED = False
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_PERSISTENT_STACK_ENABLED = False
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_GLOBAL_SCHEDULER_ENABLED = False
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_PROJECT_WATCHERS_ENABLED = False
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_MAX_DISPATCHES = 1

SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_SPECS = frozenset(
    set(SUBBLUEPRINT_WATCHER_MONITOR_SAFE_SPECS)
    | {"target.from_watcher_event", "input.click_target"}
)
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_OPS = frozenset(
    set(SUBBLUEPRINT_WATCHER_MONITOR_SAFE_OPS)
    | {"target_from_watcher_event", "click_target"}
)
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_SPECS = frozenset(
    {"input.click_target"}
)
SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_OPS = frozenset({"click_target"})


@dataclass(frozen=True)
class SubBlueprintControlledInputIssue:
    code: str
    project: str
    node_id: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "project": self.project,
            "node_id": self.node_id,
            "detail": self.detail,
        }


@dataclass
class SubBlueprintControlledInputAudit:
    root_project: str
    base_audit: SubBlueprintLimitedRuntimeAudit
    issues: list[SubBlueprintControlledInputIssue] = field(default_factory=list)
    click_nodes: list[dict[str, Any]] = field(default_factory=list)
    ok: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_project": self.root_project,
            "ok": self.ok,
            "base_audit": self.base_audit.to_dict(),
            "click_nodes": list(self.click_nodes),
            "issues": [item.to_dict() for item in self.issues],
        }


@dataclass
class SubBlueprintControlledInputScenario:
    name: str
    expected: str
    passed: bool
    error: str = ""
    audit: SubBlueprintControlledInputAudit | None = None
    runtime: RuntimeRunResult | None = None
    facts: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "expected": self.expected,
            "passed": self.passed,
            "error": self.error,
            "audit": None if self.audit is None else self.audit.to_dict(),
            "runtime": None
            if self.runtime is None
            else {
                "ok": self.runtime.ok,
                "mode": self.runtime.mode,
                "run_state": self.runtime.run_state,
                "visited": list(self.runtime.visited),
                "error": self.runtime.error,
                "variable_store": dict(self.runtime.variable_store),
                "call_results": list(self.runtime.subblueprint_call_results),
                "stack_empty": bool(self.runtime.subblueprint_call_stack_empty),
                "cross_document_debug": dict(
                    self.runtime.subblueprint_cross_document_debug or {}
                ),
            },
            "facts": dict(self.facts),
        }


@dataclass
class SubBlueprintControlledInputResult:
    ok: bool
    project: str
    scenarios: list[SubBlueprintControlledInputScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_CONTRACT
    enabled: bool = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_ENABLED
    default_on: bool = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_DEFAULT_ON
    real_probe_enabled: bool = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_REAL_PROBE_ENABLED
    persistent_stack_enabled: bool = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_PERSISTENT_STACK_ENABLED
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_GLOBAL_SCHEDULER_ENABLED
    project_watchers_enabled: bool = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_PROJECT_WATCHERS_ENABLED
    max_dispatches: int = SUBBLUEPRINT_CONTROLLED_REAL_INPUT_MAX_DISPATCHES
    ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "ready": self.ready,
            "enabled": self.enabled,
            "default_on": self.default_on,
            "real_probe_enabled": self.real_probe_enabled,
            "persistent_stack_enabled": self.persistent_stack_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "project_watchers_enabled": self.project_watchers_enabled,
            "max_dispatches": self.max_dispatches,
            "controlled_real_input_contract": CONTROLLED_REAL_INPUT_CONTRACT,
            "safe_specs": sorted(SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_SPECS),
            "safe_ops": sorted(SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_OPS),
            "exact_input_specs": sorted(
                SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_SPECS
            ),
            "exact_input_ops": sorted(
                SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_OPS
            ),
            "project": self.project,
            "errors": list(self.errors),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


def _rejection(error: str) -> RuntimeRunResult:
    return RuntimeRunResult(
        ok=False,
        error=error,
        mode="subblueprint_controlled_real_input_rejected",
        run_state="failed",
        log_lines=[f"[RUN_BLOCKED] {error}"],
    )


def audit_subblueprint_controlled_real_input_graph(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
) -> SubBlueprintControlledInputAudit:
    root = Path(project_path).resolve(strict=False)
    base = audit_subblueprint_limited_runtime_graph(
        root,
        registry,
        max_depth=max_depth,
        allowed_specs=SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_SPECS,
        allowed_ops=SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_OPS,
    )
    audit = SubBlueprintControlledInputAudit(str(root), base)

    def issue(code: str, project: str | Path, node_id: str = "", detail: str = "") -> None:
        audit.issues.append(
            SubBlueprintControlledInputIssue(code, str(project), node_id, detail)
        )

    for project_name in base.projects:
        path = Path(project_name)
        try:
            project = load_blueprint_v2(path)
        except Exception as exc:
            issue(
                "SUBBLUEPRINT_CONTROLLED_INPUT_PROJECT_INVALID",
                path,
                detail=f"{type(exc).__name__}: {exc}",
            )
            continue
        node_map = project.node_map()
        for node in project.nodes:
            if not node.enabled or node.spec != "input.click_target":
                continue
            audit.click_nodes.append(
                {
                    "project": str(path),
                    "node_id": node.id,
                    "button": str(node.params.get("button", "left") or "left"),
                }
            )
            if path.resolve(strict=False) == root:
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_ROOT_INPUT_FORBIDDEN",
                    path,
                    node.id,
                    "real input may only occur inside an explicitly called child",
                )
            if str(node.params.get("button", "left") or "left") != "left":
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_LEFT_BUTTON_ONLY",
                    path,
                    node.id,
                )
            data_edges = [
                edge
                for edge in project.edges
                if edge.enabled
                and edge.kind == "data"
                and edge.dst_node == node.id
                and edge.dst_port == "target"
            ]
            exec_edges = [
                edge
                for edge in project.edges
                if edge.enabled
                and edge.kind == "exec"
                and edge.dst_node == node.id
                and edge.dst_port == "exec_in"
            ]
            if len(data_edges) != 1 or len(exec_edges) != 1:
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_EXACT_ROUTE_REQUIRED",
                    path,
                    node.id,
                    f"data_edges={len(data_edges)} exec_edges={len(exec_edges)}",
                )
                continue
            data_source = node_map.get(data_edges[0].src_node)
            exec_source = node_map.get(exec_edges[0].src_node)
            if (
                data_source is None
                or exec_source is None
                or data_source.id != exec_source.id
                or data_source.spec != "target.from_watcher_event"
                or data_edges[0].src_port != "target"
                or exec_edges[0].src_port != "success"
            ):
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_WATCHER_TARGET_REQUIRED",
                    path,
                    node.id,
                    "click_target must receive target+success from one target.from_watcher_event",
                )
                continue
            params = data_source.params
            if not bool(params.get("require_event", True)):
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_EVENT_REQUIRED",
                    path,
                    data_source.id,
                )
            if bool(params.get("fallback_to_recognition_result", False)) or bool(
                params.get("allow_fallback", False)
            ):
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_FALLBACK_FORBIDDEN",
                    path,
                    data_source.id,
                )
            monitor_data = [
                edge
                for edge in project.edges
                if edge.enabled
                and edge.kind == "data"
                and edge.dst_node == data_source.id
                and edge.dst_port == "watcher_result"
            ]
            monitor_exec = [
                edge
                for edge in project.edges
                if edge.enabled
                and edge.kind == "exec"
                and edge.dst_node == data_source.id
                and edge.dst_port == "exec_in"
            ]
            if len(monitor_data) != 1 or len(monitor_exec) != 1:
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_MONITOR_ROUTE_REQUIRED",
                    path,
                    data_source.id,
                )
                continue
            monitor_node = node_map.get(monitor_data[0].src_node)
            if (
                monitor_node is None
                or monitor_node.spec != "monitor.poll_once"
                or monitor_exec[0].src_node != monitor_node.id
                or monitor_exec[0].src_port != "event"
                or monitor_data[0].src_port != "result"
            ):
                issue(
                    "SUBBLUEPRINT_CONTROLLED_INPUT_MONITOR_EVENT_REQUIRED",
                    path,
                    data_source.id,
                )

    if not audit.click_nodes:
        issue(
            "SUBBLUEPRINT_CONTROLLED_INPUT_CLICK_ROUTE_MISSING",
            root,
            detail="no child input.click_target route is reachable",
        )
    audit.ok = bool(base.ok and not audit.issues)
    return audit


def _simulated_parent_authority(**updates: Any) -> dict[str, Any]:
    authority = {
        "authority_schema": "subblueprint_parent_input_authority_v0_1",
        "authority_session_id": "simulated-parent-authority",
        "backend": "bound_foreground_pyautogui",
        "real_input_enabled": True,
        "ui_checkbox_confirmed": True,
        "second_confirmation_confirmed": True,
        "backend_available": True,
        "backend_dry_run": False,
        "backend_supports_mouse": True,
        "backend_supports_window_handle": True,
        "backend_requires_foreground": True,
        "bound_window_present": True,
        "bound_window_valid": True,
        "bound_window_minimized": False,
        "bound_window_hwnd": 424242,
        "bound_window_generation_match": True,
        "capture_provider": "bound_mss_headless",
        "capture_provider_eligible": True,
        "coordinate_contract_ok": True,
        "target_inside_client": True,
        "client_rect_screen": {
            "left": 0,
            "top": 0,
            "right": 1920,
            "bottom": 1080,
        },
        "emergency_stop_available": True,
        "pyautogui_failsafe_enabled": True,
        "run_stop_control_available": True,
        "prototype_enabled": True,
        "project_opt_in": True,
        "dispatch_armed": True,
        "confirmation_phrase": CONTROLLED_CONFIRMATION_PHRASE,
        "single_click_confirmed": True,
        "real_capture": True,
        "synthetic_bound_frame": False,
        "execution_mode": "simulated",
    }
    authority.update(updates)
    return authority


class _ParentOwnedControlledInputSession:
    def __init__(
        self,
        *,
        parent_authority: dict[str, Any] | None,
        delegate: InputExecutor | None,
        run_control: RunControl,
    ) -> None:
        self.parent_authority = deepcopy(parent_authority or {})
        self.delegate = delegate
        self.run_control = run_control
        self.dispatch_count = 0
        self.records: list[dict[str, Any]] = []
        self.active = False

    def __call__(self, runtime_node, runtime_plan, recognition_results=None) -> RuntimeInputResult:
        metadata = runtime_node.params.get("__output_metadata")
        metadata = dict(metadata) if isinstance(metadata, dict) else {}
        target = metadata.get("action_target")
        target = dict(target) if isinstance(target, dict) else {}
        target_meta = target.get("metadata")
        target_meta = dict(target_meta) if isinstance(target_meta, dict) else {}
        monitor = target_meta.get("monitor_consumption")
        monitor = dict(monitor) if isinstance(monitor, dict) else {}
        freshness = monitor.get("freshness_gate")
        freshness = dict(freshness) if isinstance(freshness, dict) else {}
        scope_gate = monitor.get("scope_gate")
        scope_gate = dict(scope_gate) if isinstance(scope_gate, dict) else {}
        provenance = metadata.get("subblueprint_input_provenance")
        provenance = dict(provenance) if isinstance(provenance, dict) else {}
        control_state = str(self.run_control.snapshot().get("state", "") or "")

        request = deepcopy(self.parent_authority)
        request.update(
            {
                # Child-authored params can never relax these parent-owned gates.
                "action": "mouse_click",
                "source_op": "click_target",
                "button": str(runtime_node.params.get("button", "left") or "left"),
                "route_kind": "watcher_event",
                "action_target_source_kind": str(target.get("source_kind", "") or ""),
                "target_present": bool(target),
                "target_x": target.get("x"),
                "target_y": target.get("y"),
                "coordinate_space": str(target.get("coordinate_space", "") or ""),
                "event_present": bool(target_meta.get("event_found", False)),
                "event_fresh": bool(
                    freshness.get("accepted", monitor.get("freshness_gate_accepted", False))
                ),
                "scope_match": bool(
                    scope_gate.get("accepted", monitor.get("scope_gate_accepted", False))
                ),
                "monitor_consumption_accepted": bool(monitor.get("accepted", False)),
                "event_terminal_reason": str(monitor.get("terminal_reason", "") or ""),
                "run_control_state": control_state,
                "input_service_dispatcher_ready": self.delegate is not None,
                "dispatch_count_before": self.dispatch_count,
            }
        )
        request.setdefault("target_inside_client", False)
        request["subblueprint_provenance"] = provenance
        request["parent_authority_session_id"] = str(
            self.parent_authority.get("authority_session_id", "") or ""
        )

        record: dict[str, Any] = {
            "schema_version": "subblueprint_controlled_input_record_v0_1",
            "contract": SUBBLUEPRINT_CONTROLLED_REAL_INPUT_CONTRACT,
            "parent_authority_session_id": request["parent_authority_session_id"],
            "provenance": provenance,
            "dispatch_count_before": self.dispatch_count,
            "delegate_present": self.delegate is not None,
        }

        def dispatcher(_payload: dict[str, Any]) -> dict[str, Any]:
            # The one-shot budget is consumed before crossing the external
            # executor boundary. Delegate failure cannot authorize a retry.
            self.dispatch_count += 1
            self.active = True
            try:
                if self.delegate is None:
                    return {
                        "ok": False,
                        "dry_run": True,
                        "error": "subblueprint_controlled_input_delegate_missing",
                    }
                try:
                    bridge = self.delegate(
                        runtime_node, runtime_plan, recognition_results or {}
                    )
                except TypeError:
                    bridge = self.delegate(runtime_node, runtime_plan)
                payload = dict(bridge.input_result or {})
                payload.setdefault("ok", bool(bridge.ok))
                payload.setdefault("detail", str(bridge.detail or ""))
                return payload
            finally:
                self.active = False

        decision = dispatch_controlled_real_click(
            request,
            dispatcher if self.delegate is not None else None,
        )
        dispatch_payload = decision.get("dispatch_result")
        dispatch_payload = (
            dict(dispatch_payload) if isinstance(dispatch_payload, dict) else {}
        )
        ok = bool(
            decision.get("eligible", False)
            and decision.get("dispatcher_called", False)
            and dispatch_payload.get("ok", False)
        )
        result_payload = dict(dispatch_payload)
        result_payload.update(
            {
                "schema_version": "input_result_v0",
                "ok": ok,
                "action": "mouse_click",
                "source_op": "click_target",
                "button": request.get("button", "left"),
                "backend": str(request.get("backend", "") or ""),
                "coordinate_space": str(request.get("coordinate_space", "") or ""),
                "resolved_xy": {
                    "x": request.get("target_x"),
                    "y": request.get("target_y"),
                },
                "dispatcher_call_count": int(
                    decision.get("dispatcher_call_count", 0) or 0
                ),
                "dispatch_count_after": self.dispatch_count,
                "controlled_real_input_decision": decision,
                "subblueprint_input_provenance": provenance,
                "parent_authority_session_id": request[
                    "parent_authority_session_id"
                ],
            }
        )
        if not ok:
            result_payload.setdefault(
                "error",
                str(decision.get("rejection_reason", "") or "controlled input rejected"),
            )
        record.update(
            {
                "ok": ok,
                "dispatch_count_after": self.dispatch_count,
                "decision": decision,
                "input_result": result_payload,
            }
        )
        self.records.append(record)
        return RuntimeInputResult(
            ok=ok,
            detail=(
                "subblueprint controlled input dispatched"
                if ok
                else str(result_payload.get("error", "controlled input rejected"))
            ),
            input_result=result_payload,
        )


def _fake_input_executor(runtime_node, _runtime_plan, _recognition_results=None) -> RuntimeInputResult:
    metadata = runtime_node.params.get("__output_metadata")
    metadata = dict(metadata) if isinstance(metadata, dict) else {}
    target = metadata.get("action_target")
    target = dict(target) if isinstance(target, dict) else {}
    return RuntimeInputResult(
        ok=True,
        detail="simulated transport only; no OS input",
        input_result={
            "schema_version": "input_result_v0",
            "ok": True,
            "backend": "subblueprint_controlled_fake_executor",
            "action": "mouse_click",
            "button": "left",
            "resolved_xy": {"x": target.get("x"), "y": target.get("y")},
            "coordinate_space": str(target.get("coordinate_space", "screen")),
            "dry_run": True,
            "real_input_enabled": False,
            "cursor_seized": False,
            "simulated_dispatch": True,
        },
    )


def _run_synthetic_gate_case(
    *,
    event_fresh: bool = True,
    scope_match: bool = True,
) -> tuple[RuntimeInputResult, _ParentOwnedControlledInputSession]:
    control = create_run_control()
    session = _ParentOwnedControlledInputSession(
        parent_authority=_simulated_parent_authority(),
        delegate=_fake_input_executor,
        run_control=control,
    )
    monitor = {
        "accepted": True,
        "terminal_reason": "event_consumed",
        "freshness_gate": {"accepted": bool(event_fresh)},
        "scope_gate": {"accepted": bool(scope_match)},
    }
    target = {
        "schema_version": "action_target_v1",
        "ok": True,
        "x": 120,
        "y": 80,
        "coordinate_space": "screen",
        "source_kind": "watcher_event",
        "metadata": {
            "event_found": True,
            "monitor_consumption": monitor,
        },
    }
    node = RuntimeNode(
        id="click_target",
        op="click_target",
        task_type="action",
        spec="input.click_target",
        params={
            "button": "left",
            "__output_metadata": {
                "action_target": target,
                "subblueprint_input_provenance": {
                    "root_project": "root.json",
                    "current_project": "leaf.json",
                    "call_node": "call_leaf",
                    "call_depth": 1,
                    "call_frame_id": "frame:1",
                    "scope_id": "scope:1",
                    "run_id": "run:1",
                    "node_id": "click_target",
                    "node_op": "click_target",
                },
            },
        },
    )
    plan = RuntimePlan(
        project_name="synthetic controlled input gate",
        entry_node="click_target",
        nodes=[node],
    )
    return session(node, plan, {}), session


def _collect_call_facts(
    run: RuntimeRunResult,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], bool, bool]:
    events: list[dict[str, Any]] = []
    scopes: list[dict[str, Any]] = []
    input_records: list[dict[str, Any]] = []
    monitor_empty = True
    input_empty = True
    for call in run.subblueprint_call_results:
        if not isinstance(call, dict):
            continue
        events.extend(
            dict(item)
            for item in call.get("watcher_monitor_events", [])
            if isinstance(item, dict)
        )
        scopes.extend(
            dict(item)
            for item in call.get("watcher_monitor_scope_summaries", [])
            if isinstance(item, dict)
        )
        input_records.extend(
            dict(item)
            for item in call.get("controlled_input_records", [])
            if isinstance(item, dict)
        )
        monitor_empty = monitor_empty and bool(
            call.get("temporary_monitor_state_empty", True)
        )
        input_empty = input_empty and bool(
            call.get("temporary_input_state_empty", True)
        )
    return events, scopes, input_records, monitor_empty, input_empty


def _run_once(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable: bool,
    parent_authority: dict[str, Any] | None,
    input_executor: InputExecutor | None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    control_injection: str = "",
) -> tuple[SubBlueprintControlledInputAudit, RuntimeRunResult, _ParentOwnedControlledInputSession | None]:
    audit = audit_subblueprint_controlled_real_input_graph(
        project_path, registry, max_depth=max_depth
    )
    if not enable:
        return audit, _rejection("SUBBLUEPRINT_CONTROLLED_REAL_INPUT_DISABLED"), None
    if not audit.ok:
        first = audit.issues[0] if audit.issues else None
        if first is None and audit.base_audit.issues:
            base = audit.base_audit.issues[0]
            detail = f"{base.code}: project={base.project} node={base.node_id or '-'} {base.detail}"
        elif first is not None:
            detail = f"{first.code}: project={first.project} node={first.node_id or '-'} {first.detail}"
        else:
            detail = "unknown audit failure"
        return (
            audit,
            _rejection("SUBBLUEPRINT_CONTROLLED_REAL_INPUT_GRAPH_REJECTED: " + detail.rstrip()),
            None,
        )

    plan = compile_controlled_subblueprint_project(
        project_path, registry, max_depth=max_depth
    )
    control = create_run_control()
    session = _ParentOwnedControlledInputSession(
        parent_authority=parent_authority,
        delegate=input_executor,
        run_control=control,
    )

    def executor(*, call_plan, parent_store, run_control) -> dict[str, Any]:
        recursive = run_subblueprint_recursive_dry_run(
            plan,
            registry,
            call_id=str(call_plan.id),
            parent_store=dict(parent_store),
            max_depth=max_depth,
            max_steps=max_steps,
            run_control=run_control,
            control_injection=str(control_injection or ""),
            limited_runtime_candidate=True,
            allowed_specs=SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_SPECS,
            watcher_monitor_limited_enablement=True,
            controlled_real_input_across_boundary=True,
            controlled_input_executor=session,
        )
        return {
            "ok": recursive.ok,
            "error": recursive.error,
            "interrupt": recursive.interrupt_state,
            "interruption_point": recursive.interruption_point,
            "detail": (
                "controlled_real_input_across_boundary=True "
                f"dispatch_count={recursive.controlled_input_dispatch_count} "
                f"stack_empty={recursive.stack_empty_at_end} "
                f"monitor_state_empty={recursive.temporary_monitor_state_empty} "
                f"input_state_empty={recursive.temporary_input_state_empty}"
            ),
            "parent_store_after": dict(recursive.parent_store_after),
            "child_visited": list(recursive.node_visits),
            "frames": [item.to_dict() for item in recursive.frames],
            "stack_events": [item.to_dict() for item in recursive.stack_events],
            "control_diagnostics": list(recursive.control_checkpoints),
            "watcher_monitor_events": list(recursive.watcher_monitor_event_records),
            "watcher_monitor_scope_summaries": list(
                recursive.watcher_monitor_scope_summaries
            ),
            "temporary_monitor_state_empty": bool(
                recursive.temporary_monitor_state_empty
            ),
            "controlled_input_records": list(recursive.controlled_input_records),
            "controlled_input_dispatch_count": int(
                recursive.controlled_input_dispatch_count
            ),
            "temporary_input_state_empty": bool(recursive.temporary_input_state_empty),
        }

    run = run_minimal_runtime_plan(
        plan,
        max_steps=max(1, int(max_steps)),
        self_check=False,
        skip_wait=False,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=executor,
        subblueprint_runtime_execution_foundation=True,
        subblueprint_runtime_foundation_allowed_ops=SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_OPS,
        run_control=control,
    )
    debug = attach_subblueprint_cross_document_debug(
        run, root_project=project_path, name="controlled_real_input"
    )
    events, scopes, records, monitor_empty, input_empty = _collect_call_facts(run)
    debug.update(
        {
            "watcher_monitor_events": events,
            "watcher_monitor_scope_summaries": scopes,
            "controlled_input_records": records,
            "parent_input_authority_session_id": str(
                (parent_authority or {}).get("authority_session_id", "") or ""
            ),
            "controlled_input_dispatch_count": session.dispatch_count,
            "temporary_monitor_state_empty": monitor_empty,
            "temporary_input_state_empty": input_empty and not session.active,
            "global_watcher_scheduler_enabled": False,
            "persistent_runner_stack_enabled": False,
            "real_probe_enabled": False,
        }
    )
    return audit, run, session


def create_subblueprint_controlled_real_input_demo(
    output_dir: str | Path,
    *,
    sibling_calls: int = 1,
) -> Path:
    root_path = create_subblueprint_watcher_monitor_limited_demo(
        output_dir, sibling_calls=sibling_calls
    )
    leaf_path = Path(output_dir) / "leaf.json"
    child = load_blueprint_v2(leaf_path)
    child.name = "Controlled Real-input Child"
    child.nodes = [node for node in child.nodes if node.id != "set_done"]
    child.nodes.extend(
        [
            BlueprintV2Node(
                "target_from_watcher",
                "target.from_watcher_event",
                "事件转目标",
                Position(720, 0),
                {
                    "watcher_name": "subblueprint_sync_watcher",
                    "coordinate_space": "source",
                    "require_event": True,
                    "fallback_to_recognition_result": False,
                    "allow_fallback": False,
                },
            ),
            BlueprintV2Node(
                "click_target",
                "input.click_target",
                "受控点击目标",
                Position(960, 0),
                {"button": "left", "duration": 0.0},
            ),
            BlueprintV2Node(
                "set_done",
                "variable.set",
                "提交输出",
                Position(1200, 0),
                {"name": "child_done", "value": "true", "value_type": "bool"},
            ),
        ]
    )
    child.edges = [
        edge
        for edge in child.edges
        if edge.id != "child_monitor_done"
    ]
    child.edges.extend(
        [
            BlueprintV2Edge(
                "child_monitor_target",
                "exec",
                "monitor_poll",
                "event",
                "target_from_watcher",
                "exec_in",
            ),
            BlueprintV2Edge(
                "child_monitor_result_target",
                "data",
                "monitor_poll",
                "result",
                "target_from_watcher",
                "watcher_result",
            ),
            BlueprintV2Edge(
                "child_target_click",
                "exec",
                "target_from_watcher",
                "success",
                "click_target",
                "exec_in",
            ),
            BlueprintV2Edge(
                "child_target_safe",
                "exec",
                "target_from_watcher",
                "failure",
                "safe_end",
                "exec_in",
            ),
            BlueprintV2Edge(
                "child_target_data_click",
                "data",
                "target_from_watcher",
                "target",
                "click_target",
                "target",
            ),
            BlueprintV2Edge(
                "child_click_done",
                "exec",
                "click_target",
                "success",
                "set_done",
                "exec_in",
            ),
        ]
    )
    save_blueprint_v2(child, leaf_path)
    return Path(root_path)


def run_subblueprint_controlled_real_input(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable: bool = False,
    parent_authority: dict[str, Any] | None = None,
    input_executor: InputExecutor | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
) -> SubBlueprintControlledInputResult:
    path = Path(project_path).resolve(strict=False)
    audit, run, session = _run_once(
        path,
        registry,
        enable=enable,
        parent_authority=parent_authority,
        input_executor=input_executor,
        max_depth=max_depth,
        max_steps=max_steps,
    )
    _, scopes, records, monitor_empty, input_empty = _collect_call_facts(run)
    scenario = SubBlueprintControlledInputScenario(
        "project_controlled_real_input",
        "one parent-authorized watcher-event click crosses the child boundary and every temporary state is disposed",
        bool(
            audit.ok
            and run.ok
            and session is not None
            and session.dispatch_count == 1
            and run.subblueprint_call_stack_empty
            and monitor_empty
            and input_empty
            and not session.active
            and len(records) == 1
            and all(bool(item.get("scope_disposed")) for item in scopes)
        ),
        run.error,
        audit,
        run,
        {
            "dispatch_count": 0 if session is None else session.dispatch_count,
            "record_count": len(records),
            "temporary_monitor_state_empty": monitor_empty,
            "temporary_input_state_empty": input_empty,
        },
    )
    result = SubBlueprintControlledInputResult(False, str(path), [scenario])
    result.errors = validate_subblueprint_controlled_real_input(result)
    result.ready = not result.errors
    result.ok = result.ready
    return result


def run_subblueprint_controlled_real_input_matrix(
    output_dir: str | Path,
    registry: NodeRegistry,
) -> SubBlueprintControlledInputResult:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    root = create_subblueprint_controlled_real_input_demo(output / "single")
    result = SubBlueprintControlledInputResult(False, str(root))

    audit, run, session = _run_once(
        root,
        registry,
        enable=False,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "default_off_rejected",
            "the cross-boundary real-input feature is fail-closed by default",
            (not run.ok)
            and run.error == "SUBBLUEPRINT_CONTROLLED_REAL_INPUT_DISABLED"
            and session is None,
            run.error,
            audit,
            run,
        )
    )

    audit, run, session = _run_once(
        root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    events, scopes, records, monitor_empty, input_empty = _collect_call_facts(run)
    first_record = records[0] if records else {}
    provenance = dict(first_record.get("provenance", {}) or {})
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "authorized_simulated_one_dispatch",
            "an explicit parent authority permits exactly one simulated delegate call with cross-document provenance",
            bool(
                audit.ok
                and run.ok
                and session is not None
                and session.dispatch_count == 1
                and len(records) == 1
                and first_record.get("ok")
                and provenance.get("current_project")
                and provenance.get("call_node")
                and provenance.get("call_frame_id")
                and int(provenance.get("call_depth", -1)) >= 0
                and run.subblueprint_call_stack_empty
                and monitor_empty
                and input_empty
                and not session.active
                and all(item.get("scope_disposed") for item in scopes)
            ),
            run.error,
            audit,
            run,
            {
                "dispatch_count": 0 if session is None else session.dispatch_count,
                "input_records": records,
                "event_count": len(events),
                "scope_count": len(scopes),
            },
        )
    )

    for name, authority, delegate, expected_reason in (
        (
            "missing_parent_authority_rejected",
            {},
            _fake_input_executor,
            "real_input_not_enabled",
        ),
        (
            "missing_delegate_rejected",
            _simulated_parent_authority(),
            None,
            "controlled_real_input_dispatcher_unavailable",
        ),
    ):
        case_audit, case_run, case_session = _run_once(
            root,
            registry,
            enable=True,
            parent_authority=authority,
            input_executor=delegate,
        )
        _, _, case_records, case_monitor_empty, case_input_empty = _collect_call_facts(
            case_run
        )
        decisions = [
            dict(item.get("input_result", {})).get("controlled_real_input_decision", {})
            for item in case_records
        ]
        reasons = [
            str(item.get("rejection_reason", "") or "")
            for item in decisions
            if isinstance(item, dict)
        ]
        result.scenarios.append(
            SubBlueprintControlledInputScenario(
                name,
                f"authorization fails closed with {expected_reason}",
                bool(
                    case_audit.ok
                    and not case_run.ok
                    and case_session is not None
                    and case_session.dispatch_count == 0
                    and expected_reason in reasons
                    and case_run.subblueprint_call_stack_empty
                    and case_monitor_empty
                    and case_input_empty
                    and not case_session.active
                ),
                case_run.error,
                case_audit,
                case_run,
                {"rejection_reasons": reasons},
            )
        )

    for gate_name, fresh, scope_ok, expected_reason in (
        ("stale_event_rejected_before_delegate", False, True, "event_stale_or_expired"),
        ("scope_mismatch_rejected_before_delegate", True, False, "scope_mismatch"),
    ):
        bridge, gate_session = _run_synthetic_gate_case(
            event_fresh=fresh, scope_match=scope_ok
        )
        decision = dict((bridge.input_result or {}).get("controlled_real_input_decision", {}) or {})
        result.scenarios.append(
            SubBlueprintControlledInputScenario(
                gate_name,
                f"the inherited controlled click gate rejects {expected_reason} before calling the delegate",
                bool(
                    not bridge.ok
                    and gate_session.dispatch_count == 0
                    and not gate_session.active
                    and str(decision.get("rejection_reason", "") or "") == expected_reason
                ),
                str((bridge.input_result or {}).get("error", "") or ""),
                facts={"decision": decision},
            )
        )

    sibling_root = create_subblueprint_controlled_real_input_demo(
        output / "budget", sibling_calls=2
    )
    budget_audit, budget_run, budget_session = _run_once(
        sibling_root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    _, _, budget_records, budget_monitor_empty, budget_input_empty = _collect_call_facts(
        budget_run
    )
    budget_reasons = []
    for item in budget_records:
        decision = dict(item.get("input_result", {})).get(
            "controlled_real_input_decision", {}
        )
        if isinstance(decision, dict):
            budget_reasons.append(str(decision.get("rejection_reason", "") or ""))
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "root_scoped_one_dispatch_budget",
            "a sibling call cannot obtain a second click from the same parent authority session",
            bool(
                budget_audit.ok
                and not budget_run.ok
                and budget_session is not None
                and budget_session.dispatch_count == 1
                and "controlled_real_input_dispatch_budget_exhausted" in budget_reasons
                and budget_run.subblueprint_call_stack_empty
                and budget_monitor_empty
                and budget_input_empty
                and not budget_session.active
            ),
            budget_run.error,
            budget_audit,
            budget_run,
            {"rejection_reasons": budget_reasons},
        )
    )

    unsafe_spec_dir = output / "unsafe_nodespec"
    unsafe_spec_root = create_subblueprint_controlled_real_input_demo(unsafe_spec_dir)
    unsafe_spec_leaf = load_blueprint_v2(unsafe_spec_dir / "leaf.json")
    for node in unsafe_spec_leaf.nodes:
        if node.id == "watch_template":
            node.spec = "watcher.multi_template_match"
    save_blueprint_v2(unsafe_spec_leaf, unsafe_spec_dir / "leaf.json")
    unsafe_spec_audit, unsafe_spec_run, _ = _run_once(
        unsafe_spec_root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "unauthorized_nodespec_rejected",
            "any child NodeSpec outside the exact V4.35.4 allowlist fails closed",
            (not unsafe_spec_audit.ok)
            and (not unsafe_spec_run.ok)
            and any(
                item.code == "SUBBLUEPRINT_LIMITED_RUNTIME_UNSAFE_NODE"
                for item in unsafe_spec_audit.base_audit.issues
            ),
            unsafe_spec_run.error,
            unsafe_spec_audit,
            unsafe_spec_run,
        )
    )

    unsafe_dir = output / "unsafe_button"
    unsafe_root = create_subblueprint_controlled_real_input_demo(unsafe_dir)
    unsafe_leaf = load_blueprint_v2(unsafe_dir / "leaf.json")
    for node in unsafe_leaf.nodes:
        if node.id == "click_target":
            node.params["button"] = "right"
    save_blueprint_v2(unsafe_leaf, unsafe_dir / "leaf.json")
    unsafe_audit, unsafe_run, _ = _run_once(
        unsafe_root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "non_left_button_rejected",
            "the graph audit rejects every non-left click before Runner execution",
            (not unsafe_audit.ok)
            and (not unsafe_run.ok)
            and any(
                item.code == "SUBBLUEPRINT_CONTROLLED_INPUT_LEFT_BUTTON_ONLY"
                for item in unsafe_audit.issues
            ),
            unsafe_run.error,
            unsafe_audit,
            unsafe_run,
        )
    )

    fallback_dir = output / "unsafe_fallback"
    fallback_root = create_subblueprint_controlled_real_input_demo(fallback_dir)
    fallback_leaf = load_blueprint_v2(fallback_dir / "leaf.json")
    for node in fallback_leaf.nodes:
        if node.id == "target_from_watcher":
            node.params["allow_fallback"] = True
    save_blueprint_v2(fallback_leaf, fallback_dir / "leaf.json")
    fallback_audit, fallback_run, _ = _run_once(
        fallback_root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "fallback_target_rejected",
            "fallback coordinates cannot authorize a child real-input request",
            (not fallback_audit.ok)
            and (not fallback_run.ok)
            and any(
                item.code == "SUBBLUEPRINT_CONTROLLED_INPUT_FALLBACK_FORBIDDEN"
                for item in fallback_audit.issues
            ),
            fallback_run.error,
            fallback_audit,
            fallback_run,
        )
    )

    root_input_dir = output / "unsafe_root_input"
    root_input = create_subblueprint_controlled_real_input_demo(root_input_dir)
    root_project = load_blueprint_v2(root_input)
    root_project.nodes.append(
        BlueprintV2Node(
            "root_click",
            "input.click_target",
            "非法根输入",
            Position(0, 300),
            {"button": "left"},
        )
    )
    save_blueprint_v2(root_project, root_input)
    root_input_audit, root_input_run, _ = _run_once(
        root_input,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "root_input_rejected",
            "parent graph input nodes are never smuggled through the child-only authority",
            (not root_input_audit.ok)
            and (not root_input_run.ok)
            and any(
                item.code == "SUBBLUEPRINT_CONTROLLED_INPUT_ROOT_INPUT_FORBIDDEN"
                for item in root_input_audit.issues
            ),
            root_input_run.error,
            root_input_audit,
            root_input_run,
        )
    )

    for injection, expected_state in (
        ("cancel_at_leaf_node", "cancelled"),
        ("stop_at_leaf_node", "stopped"),
        ("timeout_at_leaf_node", "timeout"),
    ):
        control_audit, control_run, control_session = _run_once(
            root,
            registry,
            enable=True,
            parent_authority=_simulated_parent_authority(),
            input_executor=_fake_input_executor,
            control_injection=injection,
        )
        _, control_scopes, control_records, monitor_empty, input_empty = _collect_call_facts(
            control_run
        )
        result.scenarios.append(
            SubBlueprintControlledInputScenario(
                f"{expected_state}_before_input_cleanup",
                f"{expected_state} before the child input node dispatches nothing and clears every temporary state",
                bool(
                    control_audit.ok
                    and not control_run.ok
                    and control_run.run_state == expected_state
                    and control_session is not None
                    and control_session.dispatch_count == 0
                    and not control_records
                    and control_run.subblueprint_call_stack_empty
                    and monitor_empty
                    and input_empty
                    and not control_session.active
                    and all(item.get("scope_disposed") for item in control_scopes)
                ),
                control_run.error,
                control_audit,
                control_run,
                {"injection": injection},
            )
        )

    class _FailOnce:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, _node, _plan, _results=None) -> RuntimeInputResult:
            self.calls += 1
            return RuntimeInputResult(
                ok=False,
                detail="deterministic delegate failure",
                input_result={
                    "schema_version": "input_result_v0",
                    "ok": False,
                    "dry_run": True,
                    "error": "deterministic_delegate_failure",
                },
            )

    failing_delegate = _FailOnce()
    fail_audit, fail_run, fail_session = _run_once(
        root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=failing_delegate,
    )
    _, _, fail_records, fail_monitor_empty, fail_input_empty = _collect_call_facts(
        fail_run
    )
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "delegate_failure_consumes_budget",
            "an attempted external dispatch consumes the one-shot budget even when the delegate fails",
            bool(
                fail_audit.ok
                and not fail_run.ok
                and fail_session is not None
                and failing_delegate.calls == 1
                and fail_session.dispatch_count == 1
                and len(fail_records) == 1
                and fail_run.subblueprint_call_stack_empty
                and fail_monitor_empty
                and fail_input_empty
                and not fail_session.active
                and len(list((fail_run.subblueprint_cross_document_debug or {}).get("failure_trace", []) or [])) >= 2
                and dict((fail_run.subblueprint_cross_document_debug or {}).get("deepest_failure_target", {}) or {}).get("node_id") == "click_target"
            ),
            fail_run.error,
            fail_audit,
            fail_run,
        )
    )

    # Runtime op allowlist remains independently authoritative even if a plan is
    # tampered after graph audit.
    plan = compile_controlled_subblueprint_project(root, registry, max_depth=8)
    original_op = plan.nodes[0].op
    plan.nodes[0].op = "key_press"
    op_run = run_minimal_runtime_plan(
        plan,
        max_steps=8,
        self_check=False,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        subblueprint_runtime_execution_foundation=True,
        subblueprint_runtime_foundation_allowed_ops=SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_OPS,
    )
    plan.nodes[0].op = original_op
    result.scenarios.append(
        SubBlueprintControlledInputScenario(
            "unauthorized_runtime_op_rejected",
            "RuntimePlan rejects an input op outside the exact child click_target allowlist",
            (not op_run.ok)
            and "SUBBLUEPRINT_RUNTIME_FOUNDATION_UNSAFE_PARENT_OP" in op_run.error,
            op_run.error,
            runtime=op_run,
        )
    )

    result.errors = validate_subblueprint_controlled_real_input(result, matrix=True)
    result.ready = not result.errors
    result.ok = result.ready
    return result


def validate_subblueprint_controlled_real_input(
    result: SubBlueprintControlledInputResult,
    *,
    matrix: bool = False,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_CONTROLLED_REAL_INPUT_CONTRACT:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_CONTRACT_INVALID")
    if not result.enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_FEATURE_MUST_EXIST")
    if result.default_on:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_DEFAULT_MUST_BE_OFF")
    if result.real_probe_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_REAL_PROBE_MUST_BE_OFF")
    if result.persistent_stack_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_PERSISTENT_STACK_MUST_BE_OFF")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_GLOBAL_SCHEDULER_MUST_BE_OFF")
    if result.project_watchers_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_PROJECT_WATCHERS_MUST_BE_OFF")
    if result.max_dispatches != 1:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_BUDGET_MUST_BE_ONE")
    if SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_SPECS != {"input.click_target"}:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_SPEC_ALLOWLIST_DRIFT")
    if SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_OPS != {"click_target"}:
        errors.append("SUBBLUEPRINT_CONTROLLED_INPUT_OP_ALLOWLIST_DRIFT")
    for scenario in result.scenarios:
        if not scenario.passed:
            errors.append(
                f"SUBBLUEPRINT_CONTROLLED_INPUT_SCENARIO_FAILED:{scenario.name}:{scenario.error or '-'}"
            )
    if matrix:
        expected = {
            "default_off_rejected",
            "authorized_simulated_one_dispatch",
            "missing_parent_authority_rejected",
            "missing_delegate_rejected",
            "stale_event_rejected_before_delegate",
            "scope_mismatch_rejected_before_delegate",
            "root_scoped_one_dispatch_budget",
            "unauthorized_nodespec_rejected",
            "non_left_button_rejected",
            "fallback_target_rejected",
            "root_input_rejected",
            "cancelled_before_input_cleanup",
            "stopped_before_input_cleanup",
            "timeout_before_input_cleanup",
            "delegate_failure_consumes_budget",
            "unauthorized_runtime_op_rejected",
        }
        names = {item.name for item in result.scenarios}
        if names != expected:
            errors.append(
                "SUBBLUEPRINT_CONTROLLED_INPUT_MATRIX_INCOMPLETE:"
                + ",".join(sorted(expected - names))
            )
    return list(dict.fromkeys(errors))


def render_subblueprint_controlled_real_input(
    result: SubBlueprintControlledInputResult,
) -> str:
    lines = [
        "SubBlueprint Controlled Real-input Across Boundary v0.1",
        "=======================================================",
        f"Contract: {result.contract}",
        f"OK: {result.ok}",
        f"Ready: {result.ready}",
        f"Project: {result.project}",
        f"Default on: {result.default_on}",
        f"Max dispatches per parent authority session: {result.max_dispatches}",
        f"Real probe enabled: {result.real_probe_enabled}",
        f"Persistent Runner stack enabled: {result.persistent_stack_enabled}",
        f"Global Watcher Scheduler enabled: {result.global_watcher_scheduler_enabled}",
        f"Project watchers enabled: {result.project_watchers_enabled}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(
            f"  [{'OK' if item.passed else 'FAILED'}] {item.name}: {item.expected}"
        )
        if item.error:
            lines.append(f"       error={item.error}")
    if result.errors:
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in result.errors)
    lines.extend(
        [
            "",
            "Boundary:",
            "  - Parent authority owns confirmations, backend/window state and the one-shot budget.",
            "  - Child Blueprint may only request input.click_target from a consumed watcher event.",
            "  - Self-test uses an injected simulated transport and never sends OS input.",
            "  - Real probe, Global Watcher Scheduler and persistent call stacks remain disabled.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_subblueprint_controlled_real_input(
    result: SubBlueprintControlledInputResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_controlled_real_input.json"
    text_path = output / "subblueprint_controlled_real_input.txt"
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    text_path.write_text(
        render_subblueprint_controlled_real_input(result), encoding="utf-8"
    )
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_CONTROLLED_REAL_INPUT_CONTRACT",
    "SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_SPECS",
    "SUBBLUEPRINT_CONTROLLED_REAL_INPUT_SAFE_OPS",
    "SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_SPECS",
    "SUBBLUEPRINT_CONTROLLED_REAL_INPUT_EXACT_INPUT_OPS",
    "SubBlueprintControlledInputResult",
    "audit_subblueprint_controlled_real_input_graph",
    "create_subblueprint_controlled_real_input_demo",
    "run_subblueprint_controlled_real_input",
    "run_subblueprint_controlled_real_input_matrix",
    "validate_subblueprint_controlled_real_input",
    "render_subblueprint_controlled_real_input",
    "write_subblueprint_controlled_real_input",
]
