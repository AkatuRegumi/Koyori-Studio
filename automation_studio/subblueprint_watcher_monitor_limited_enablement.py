from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    Position,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC
from automation_studio.subblueprint_controlled_runner import compile_controlled_subblueprint_project
from automation_studio.subblueprint_cross_document_debug import attach_subblueprint_cross_document_debug
from automation_studio.subblueprint_limited_runtime_candidate import (
    SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS,
    SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS,
    SubBlueprintLimitedRuntimeAudit,
    audit_subblueprint_limited_runtime_graph,
)
from automation_studio.subblueprint_recursive_dry_run import (
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    run_subblueprint_recursive_dry_run,
)

SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_CONTRACT = (
    "subblueprint_watcher_monitor_limited_enablement_v0_1"
)
SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_ENABLED = True
SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_DEFAULT_ON = False
SUBBLUEPRINT_WATCHER_MONITOR_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_WATCHER_MONITOR_REAL_PROBE_ENABLED = False
SUBBLUEPRINT_WATCHER_MONITOR_PERSISTENT_STACK_ENABLED = False
SUBBLUEPRINT_WATCHER_MONITOR_GLOBAL_SCHEDULER_ENABLED = False
SUBBLUEPRINT_WATCHER_MONITOR_CONTROLLED_ROUTE_ENABLED = False

# V0.1 is intentionally exact.  Project-level watcher definitions remain
# forbidden; only two synchronous Runtime nodes may participate in one child
# call scope, using mock/typed RecognitionResult data and a short-lived bus.
SUBBLUEPRINT_WATCHER_MONITOR_SAFE_SPECS = frozenset(
    set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS)
    | {"watcher.template_match", "monitor.poll_once"}
)
SUBBLUEPRINT_WATCHER_MONITOR_SAFE_OPS = frozenset(
    set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS)
    | {"watcher_template_match", "monitor_poll_once"}
)
SUBBLUEPRINT_WATCHER_MONITOR_EXACT_SPECS = frozenset(
    {"watcher.template_match", "monitor.poll_once"}
)
SUBBLUEPRINT_WATCHER_MONITOR_EXACT_OPS = frozenset(
    {"watcher_template_match", "monitor_poll_once"}
)


@dataclass
class SubBlueprintWatcherMonitorScenario:
    name: str
    expected: str
    passed: bool
    error: str = ""
    audit: SubBlueprintLimitedRuntimeAudit | None = None
    runtime: RuntimeRunResult | None = None
    facts: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        runtime_payload: dict[str, Any] | None = None
        if self.runtime is not None:
            runtime_payload = {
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
            }
        return {
            "name": self.name,
            "expected": self.expected,
            "passed": self.passed,
            "error": self.error,
            "audit": None if self.audit is None else self.audit.to_dict(),
            "runtime": runtime_payload,
            "facts": dict(self.facts),
        }


@dataclass
class SubBlueprintWatcherMonitorResult:
    ok: bool
    project: str
    scenarios: list[SubBlueprintWatcherMonitorScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_CONTRACT
    enabled: bool = SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_ENABLED
    default_on: bool = SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_DEFAULT_ON
    real_input_enabled: bool = SUBBLUEPRINT_WATCHER_MONITOR_REAL_INPUT_ENABLED
    real_probe_enabled: bool = SUBBLUEPRINT_WATCHER_MONITOR_REAL_PROBE_ENABLED
    persistent_stack_enabled: bool = SUBBLUEPRINT_WATCHER_MONITOR_PERSISTENT_STACK_ENABLED
    global_watcher_scheduler_enabled: bool = (
        SUBBLUEPRINT_WATCHER_MONITOR_GLOBAL_SCHEDULER_ENABLED
    )
    controlled_route_enabled: bool = (
        SUBBLUEPRINT_WATCHER_MONITOR_CONTROLLED_ROUTE_ENABLED
    )
    ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "ready": self.ready,
            "enabled": self.enabled,
            "default_on": self.default_on,
            "real_input_enabled": self.real_input_enabled,
            "real_probe_enabled": self.real_probe_enabled,
            "persistent_stack_enabled": self.persistent_stack_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "controlled_route_enabled": self.controlled_route_enabled,
            "safe_specs": sorted(SUBBLUEPRINT_WATCHER_MONITOR_SAFE_SPECS),
            "safe_ops": sorted(SUBBLUEPRINT_WATCHER_MONITOR_SAFE_OPS),
            "exact_watcher_monitor_specs": sorted(
                SUBBLUEPRINT_WATCHER_MONITOR_EXACT_SPECS
            ),
            "exact_watcher_monitor_ops": sorted(
                SUBBLUEPRINT_WATCHER_MONITOR_EXACT_OPS
            ),
            "project": self.project,
            "errors": list(self.errors),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


def _rejection(error: str) -> RuntimeRunResult:
    return RuntimeRunResult(
        ok=False,
        error=error,
        mode="subblueprint_watcher_monitor_limited_rejected",
        run_state="failed",
        log_lines=[f"[RUN_BLOCKED] {error}"],
    )


def _collect_call_facts(run: RuntimeRunResult) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    events: list[dict[str, Any]] = []
    scopes: list[dict[str, Any]] = []
    temporary_empty = True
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
        temporary_empty = temporary_empty and bool(
            call.get("temporary_monitor_state_empty", True)
        )
    return events, scopes, temporary_empty


def _run_once(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable: bool,
    initial_variable_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    control_injection: str = "",
    monitor_fault_injection: str = "",
) -> tuple[SubBlueprintLimitedRuntimeAudit, RuntimeRunResult]:
    audit = audit_subblueprint_limited_runtime_graph(
        project_path,
        registry,
        max_depth=max_depth,
        allowed_specs=SUBBLUEPRINT_WATCHER_MONITOR_SAFE_SPECS,
        allowed_ops=SUBBLUEPRINT_WATCHER_MONITOR_SAFE_OPS,
    )
    if not enable:
        return audit, _rejection("SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_DISABLED")
    if not audit.ok:
        first = audit.issues[0]
        detail = (
            f"{first.code}: project={first.project} node={first.node_id or '-'} "
            f"spec={first.spec or '-'} {first.detail}"
        ).rstrip()
        return audit, _rejection(
            "SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_GRAPH_REJECTED: " + detail
        )

    plan = compile_controlled_subblueprint_project(
        project_path, registry, max_depth=max_depth
    )
    control = create_run_control()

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
            allowed_specs=SUBBLUEPRINT_WATCHER_MONITOR_SAFE_SPECS,
            watcher_monitor_limited_enablement=True,
            watcher_monitor_fault_injection=str(
                monitor_fault_injection or ""
            ).strip(),
        )
        return {
            "ok": recursive.ok,
            "error": recursive.error,
            "interrupt": recursive.interrupt_state,
            "interruption_point": recursive.interruption_point,
            "detail": (
                "watcher_monitor_limited=True "
                f"events={len(recursive.watcher_monitor_event_records)} "
                f"scopes={len(recursive.watcher_monitor_scope_summaries)} "
                f"stack_empty={recursive.stack_empty_at_end} "
                f"monitor_state_empty={recursive.temporary_monitor_state_empty}"
            ),
            "parent_store_after": dict(recursive.parent_store_after),
            "child_visited": list(recursive.node_visits),
            "frames": [item.to_dict() for item in recursive.frames],
            "stack_events": [item.to_dict() for item in recursive.stack_events],
            "control_diagnostics": list(recursive.control_checkpoints),
            "watcher_monitor_events": list(
                recursive.watcher_monitor_event_records
            ),
            "watcher_monitor_scope_summaries": list(
                recursive.watcher_monitor_scope_summaries
            ),
            "temporary_monitor_state_empty": bool(
                recursive.temporary_monitor_state_empty
            ),
        }

    run = run_minimal_runtime_plan(
        plan,
        max_steps=max(1, int(max_steps)),
        self_check=False,
        skip_wait=False,
        initial_variable_store=dict(initial_variable_store or {}),
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=executor,
        subblueprint_runtime_execution_foundation=True,
        subblueprint_runtime_foundation_allowed_ops=SUBBLUEPRINT_WATCHER_MONITOR_SAFE_OPS,
        run_control=control,
    )
    debug = attach_subblueprint_cross_document_debug(
        run, root_project=project_path, name="watcher_monitor_limited"
    )
    events, scopes, temporary_empty = _collect_call_facts(run)
    debug["watcher_monitor_events"] = events
    debug["watcher_monitor_scope_summaries"] = scopes
    debug["temporary_monitor_state_empty"] = temporary_empty
    debug["global_watcher_scheduler_enabled"] = False
    debug["real_input_enabled"] = False
    debug["real_probe_enabled"] = False
    return audit, run


def run_subblueprint_watcher_monitor_limited_enablement(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable: bool = False,
    initial_variable_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
) -> SubBlueprintWatcherMonitorResult:
    path = Path(project_path).resolve(strict=False)
    audit, run = _run_once(
        path,
        registry,
        enable=enable,
        initial_variable_store=initial_variable_store,
        max_depth=max_depth,
        max_steps=max_steps,
    )
    events, scopes, temporary_empty = _collect_call_facts(run)
    scenario = SubBlueprintWatcherMonitorScenario(
        name="project_limited_enablement",
        expected=(
            "explicit exact allowlist run completes; every child scope is disposed "
            "without real executors or a global scheduler"
        ),
        passed=bool(
            run.ok
            and audit.ok
            and run.mode == "subblueprint_runtime_execution_foundation"
            and run.subblueprint_call_stack_empty
            and temporary_empty
            and all(bool(item.get("scope_disposed", False)) for item in scopes)
            and all(
                int(item.get("live_unacked_claim_count_after_cleanup", 0) or 0) == 0
                for item in scopes
            )
        ),
        error=run.error,
        audit=audit,
        runtime=run,
        facts={
            "event_count": len(events),
            "scope_count": len(scopes),
            "temporary_monitor_state_empty": temporary_empty,
        },
    )
    result = SubBlueprintWatcherMonitorResult(
        ok=False, project=str(path), scenarios=[scenario]
    )
    result.errors = validate_subblueprint_watcher_monitor_limited_enablement(result)
    result.ready = not result.errors
    result.ok = result.ready
    return result


def create_subblueprint_watcher_monitor_limited_demo(
    output_dir: str | Path,
    *,
    sibling_calls: int = 1,
) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    child = BlueprintV2Project(
        name="Watcher Monitor Limited Child",
        entry_node="start",
        interface=BlueprintV2Interface(
            outputs=[BlueprintV2InterfacePort("child_done", "bool", "data")]
        ),
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "watch_template",
                "watcher.template_match",
                "同步模板 Watcher",
                Position(240, 0),
                {
                    "watcher_name": "subblueprint_sync_watcher",
                    "threshold": 0.85,
                    "mock_hit": True,
                    "mock_score": 0.97,
                    "mock_x": 120,
                    "mock_y": 80,
                    "mock_width": 20,
                    "mock_height": 10,
                    "timeout": 0.0,
                    "interval": 0.0,
                    "stable_hits": 1,
                    "scope": "inline",
                    "scope_policy": "explicit_or_any",
                },
            ),
            BlueprintV2Node(
                "monitor_poll",
                "monitor.poll_once",
                "同步 Monitor",
                Position(480, 0),
                {
                    "monitor_name": "subblueprint_sync_monitor",
                    "max_age_ms": 1000,
                    "scope": "inline",
                    "scope_policy": "explicit_or_any",
                },
            ),
            BlueprintV2Node(
                "set_done",
                "variable.set",
                "提交输出",
                Position(720, 0),
                {"name": "child_done", "value": "true", "value_type": "bool"},
            ),
            BlueprintV2Node(
                "safe_end",
                "core.log",
                "安全结束",
                Position(720, 180),
                {"message": "watcher or monitor did not accept an event"},
            ),
            BlueprintV2Node(
                "template_asset",
                "resource.template_image",
                "模板资源",
                Position(200, 260),
                {"path": "assets/subblueprint_watcher_mock.png", "threshold": 0.85},
            ),
            BlueprintV2Node(
                "capture_source",
                "resource.capture_source",
                "截图源资源",
                Position(420, 260),
                {"source": "screen"},
            ),
        ],
        edges=[
            BlueprintV2Edge("child_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("child_watch_monitor", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("child_watch_safe", "exec", "watch_template", "failure", "safe_end", "exec_in"),
            BlueprintV2Edge("child_monitor_done", "exec", "monitor_poll", "event", "set_done", "exec_in"),
            BlueprintV2Edge("child_monitor_safe", "exec", "monitor_poll", "no_event", "safe_end", "exec_in"),
            BlueprintV2Edge("child_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("child_template_resource", "resource", "template_asset", "template", "watch_template", "template"),
            BlueprintV2Edge("child_capture_resource", "resource", "capture_source", "capture_source", "watch_template", "capture_source"),
        ],
        settings={"event_ttl_ms": 1000, "event_max_age_ms": 1000},
    )
    child_path = output / "leaf.json"
    save_blueprint_v2(child, child_path)

    count = max(1, int(sibling_calls))
    refs = [BlueprintV2SubBlueprintRef("child", "leaf.json", "Child")]
    nodes = [BlueprintV2Node("start", "core.start", "开始", Position(0, 0))]
    edges: list[BlueprintV2Edge] = []
    previous_node = "start"
    previous_port = "success"
    for index in range(1, count + 1):
        call_id = f"call_child_{index}"
        nodes.append(
            BlueprintV2Node(
                call_id,
                SUBBLUEPRINT_CALL_SPEC,
                f"调用子蓝图 {index}",
                Position(index * 260, 0),
                {
                    "reference_id": "child",
                    "input_bindings": {},
                    "output_bindings": {"child_done": f"child_done_{index}"},
                },
            )
        )
        edges.append(
            BlueprintV2Edge(
                f"root_to_call_{index}",
                "exec",
                previous_node,
                previous_port,
                call_id,
                "exec_in",
            )
        )
        previous_node = call_id
        previous_port = "success"
    nodes.append(
        BlueprintV2Node(
            "root_done",
            "core.log",
            "根完成",
            Position((count + 1) * 260, 0),
            {"message": "subblueprint watcher monitor limited done"},
        )
    )
    edges.append(
        BlueprintV2Edge(
            "root_done_edge", "exec", previous_node, previous_port, "root_done", "exec_in"
        )
    )
    root = BlueprintV2Project(
        name="Watcher Monitor Limited Root",
        entry_node="start",
        subblueprints=refs,
        nodes=nodes,
        edges=edges,
    )
    root_path = output / "root.json"
    save_blueprint_v2(root, root_path)
    return root_path


def _create_subblueprint_watcher_monitor_deep_failure_demo(
    output_dir: str | Path,
) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    leaf = BlueprintV2Project(
        name="Watcher Monitor Deep Failure Leaf",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "watch_template",
                "watcher.template_match",
                "同步模板 Watcher",
                Position(220, 0),
                {
                    "watcher_name": "deep_failure_watcher",
                    "threshold": 0.85,
                    "mock_hit": True,
                    "mock_score": 0.98,
                    "mock_x": 160,
                    "mock_y": 90,
                    "mock_width": 24,
                    "mock_height": 12,
                    "scope": "inline",
                    "scope_policy": "explicit_or_any",
                },
            ),
            BlueprintV2Node(
                "monitor_poll",
                "monitor.poll_once",
                "同步 Monitor",
                Position(440, 0),
                {
                    "monitor_name": "deep_failure_monitor",
                    "max_age_ms": 1000,
                    "scope": "inline",
                    "scope_policy": "explicit_or_any",
                },
            ),
            BlueprintV2Node(
                "assert_fail",
                "state.assert",
                "确定性深层失败",
                Position(660, 0),
                {"expected_state": "unreachable_subblueprint_state"},
            ),
            BlueprintV2Node(
                "safe_end",
                "core.log",
                "未命中安全结束",
                Position(660, 180),
                {"message": "watcher/monitor did not produce a fresh event"},
            ),
            BlueprintV2Node(
                "template_asset",
                "resource.template_image",
                "模板资源",
                Position(220, 260),
                {"path": "assets/subblueprint_watcher_mock.png", "threshold": 0.85},
            ),
            BlueprintV2Node(
                "capture_source",
                "resource.capture_source",
                "截图源资源",
                Position(440, 260),
                {"source": "screen"},
            ),
        ],
        edges=[
            BlueprintV2Edge("leaf_start_watch", "exec", "start", "success", "watch_template", "exec_in"),
            BlueprintV2Edge("leaf_watch_monitor", "exec", "watch_template", "success", "monitor_poll", "exec_in"),
            BlueprintV2Edge("leaf_watch_safe", "exec", "watch_template", "failure", "safe_end", "exec_in"),
            BlueprintV2Edge("leaf_monitor_fail", "exec", "monitor_poll", "event", "assert_fail", "exec_in"),
            BlueprintV2Edge("leaf_monitor_safe", "exec", "monitor_poll", "no_event", "safe_end", "exec_in"),
            BlueprintV2Edge("leaf_result_monitor", "data", "watch_template", "result", "monitor_poll", "watcher_result"),
            BlueprintV2Edge("leaf_template_resource", "resource", "template_asset", "template", "watch_template", "template"),
            BlueprintV2Edge("leaf_capture_resource", "resource", "capture_source", "capture_source", "watch_template", "capture_source"),
        ],
        settings={"event_ttl_ms": 1000, "event_max_age_ms": 1000},
    )
    save_blueprint_v2(leaf, output / "leaf.json")

    middle = BlueprintV2Project(
        name="Watcher Monitor Deep Failure Middle",
        entry_node="start",
        subblueprints=[BlueprintV2SubBlueprintRef("leaf", "leaf.json", "Leaf")],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "call_leaf",
                SUBBLUEPRINT_CALL_SPEC,
                "调用叶子蓝图",
                Position(240, 0),
                {
                    "reference_id": "leaf",
                    "input_bindings": {},
                    "output_bindings": {},
                },
            ),
            BlueprintV2Node(
                "middle_done",
                "core.log",
                "中层完成",
                Position(480, 0),
                {"message": "unexpected middle success"},
            ),
        ],
        edges=[
            BlueprintV2Edge("middle_start_call", "exec", "start", "success", "call_leaf", "exec_in"),
            BlueprintV2Edge("middle_call_done", "exec", "call_leaf", "success", "middle_done", "exec_in"),
        ],
    )
    save_blueprint_v2(middle, output / "middle.json")

    root = BlueprintV2Project(
        name="Watcher Monitor Deep Failure Root",
        entry_node="start",
        subblueprints=[BlueprintV2SubBlueprintRef("middle", "middle.json", "Middle")],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "call_middle",
                SUBBLUEPRINT_CALL_SPEC,
                "调用中层蓝图",
                Position(260, 0),
                {
                    "reference_id": "middle",
                    "input_bindings": {},
                    "output_bindings": {},
                },
            ),
        ],
        edges=[
            BlueprintV2Edge("root_start_middle", "exec", "start", "success", "call_middle", "exec_in"),
        ],
    )
    root_path = output / "root.json"
    save_blueprint_v2(root, root_path)
    return root_path


def _stale_bus_facts() -> dict[str, Any]:
    bus = DetectionBusPrototype(run_id="subblueprint_stale_test", default_ttl_ms=10)
    t0 = time.monotonic()
    published = bus.publish(
        run_id="subblueprint_stale_test",
        frame_id="frame_stale",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        scope="inline",
        ttl_ms=10,
        timestamp_monotonic=t0,
        payload={"matched": True, "score": 0.99, "point": {"x": 1, "y": 1}},
    )
    queried = bus.query(
        run_id="subblueprint_stale_test",
        scope="inline",
        active_only=True,
        now_monotonic=t0 + 0.050,
    )
    return {
        "published": published,
        "query": queried,
        "stale_rejected": bool(
            published.get("ok") and int(queried.get("candidate_count", 0) or 0) == 0
        ),
    }


def run_subblueprint_watcher_monitor_limited_enablement_matrix(
    output_dir: str | Path,
    registry: NodeRegistry,
) -> SubBlueprintWatcherMonitorResult:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    root = create_subblueprint_watcher_monitor_limited_demo(output / "single")
    result = SubBlueprintWatcherMonitorResult(ok=False, project=str(root.resolve(strict=False)))

    audit_off, run_off = _run_once(root, registry, enable=False)
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "default_off_rejected",
            "feature gate is explicit and defaults to closed",
            (not run_off.ok)
            and "SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_DISABLED" in run_off.error,
            run_off.error,
            audit_off,
            run_off,
        )
    )

    audit_ok, run_ok = _run_once(root, registry, enable=True)
    events, scopes, temporary_empty = _collect_call_facts(run_ok)
    publish_events = [item for item in events if item.get("record_type") == "watcher_publish"]
    consume_events = [item for item in events if item.get("record_type") == "monitor_consume"]
    success_facts = {
        "events": events,
        "scopes": scopes,
        "temporary_monitor_state_empty": temporary_empty,
        "publish_count": len(publish_events),
        "consume_count": len(consume_events),
        "provenance_complete": all(
            item.get("root_project")
            and item.get("current_project")
            and item.get("call_node")
            and item.get("call_frame_id")
            for item in events
        ),
    }
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "safe_sync_watcher_monitor_success",
            "one child call publishes and consumes one fresh event with document/depth provenance",
            bool(
                run_ok.ok
                and audit_ok.ok
                and run_ok.variable_store.get("child_done_1") is True
                and publish_events
                and consume_events
                and success_facts["provenance_complete"]
                and temporary_empty
                and scopes
                and all(item.get("scope_disposed") for item in scopes)
                and all(
                    int(item.get("live_unacked_claim_count_after_cleanup", 0) or 0) == 0
                    for item in scopes
                )
            ),
            run_ok.error,
            audit_ok,
            run_ok,
            success_facts,
        )
    )

    ack_fault_audit, ack_fault_run = _run_once(
        root,
        registry,
        enable=True,
        monitor_fault_injection="ack_lost",
    )
    ack_fault_events, ack_fault_scopes, ack_fault_empty = _collect_call_facts(
        ack_fault_run
    )
    ack_fault_monitor_records = [
        item
        for item in ack_fault_events
        if item.get("record_type") == "monitor_consume"
    ]
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "claim_release_after_ack_failure",
            "an unacked claim is abandoned during child-scope disposal and the claim ledger balances",
            bool(
                ack_fault_run.ok
                and ack_fault_audit.ok
                and ack_fault_empty
                and ack_fault_scopes
                and all(item.get("scope_disposed") for item in ack_fault_scopes)
                and all(item.get("claim_balance_ok") for item in ack_fault_scopes)
                and any(int(item.get("claim_count", 0) or 0) == 1 for item in ack_fault_scopes)
                and any(int(item.get("ack_count", 0) or 0) == 0 for item in ack_fault_scopes)
                and any(int(item.get("released_claim_count", 0) or 0) == 1 for item in ack_fault_scopes)
                and any(
                    cleanup.get("operation") == "abandon"
                    and cleanup.get("ok") is True
                    for item in ack_fault_scopes
                    for cleanup in item.get("cleanup_results", [])
                    if isinstance(cleanup, dict)
                )
                and any(
                    record.get("detail", {}).get("ack_succeeded") is False
                    for record in ack_fault_monitor_records
                )
            ),
            ack_fault_run.error,
            ack_fault_audit,
            ack_fault_run,
            {
                "fault_injection": "ack_lost",
                "scopes": ack_fault_scopes,
                "controlled_route_enabled": False,
            },
        )
    )

    sibling_root = create_subblueprint_watcher_monitor_limited_demo(
        output / "siblings", sibling_calls=2
    )
    sibling_audit, sibling_run = _run_once(sibling_root, registry, enable=True)
    sibling_events, sibling_scopes, sibling_empty = _collect_call_facts(sibling_run)
    scope_ids = [str(item.get("scope_id", "")) for item in sibling_scopes]
    run_ids = [str(item.get("run_id", "")) for item in sibling_scopes]
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "sibling_scope_isolation",
            "two sibling calls receive distinct short-lived DetectionBus scopes",
            bool(
                sibling_run.ok
                and sibling_audit.ok
                and sibling_run.variable_store.get("child_done_1") is True
                and sibling_run.variable_store.get("child_done_2") is True
                and len(sibling_scopes) == 2
                and len(set(scope_ids)) == 2
                and len(set(run_ids)) == 2
                and sibling_empty
                and all(item.get("active_scope_count_after") == 0 for item in sibling_scopes)
                and len([item for item in sibling_events if item.get("record_type") == "watcher_publish"]) == 2
            ),
            sibling_run.error,
            sibling_audit,
            sibling_run,
            {"scope_ids": scope_ids, "run_ids": run_ids},
        )
    )

    unsafe_dir = output / "unsafe"
    unsafe_root = create_subblueprint_watcher_monitor_limited_demo(unsafe_dir)
    unsafe_child_path = unsafe_dir / "leaf.json"
    unsafe_child = load_blueprint_v2(unsafe_child_path)
    for node in unsafe_child.nodes:
        if node.id == "watch_template":
            node.spec = "watcher.multi_template_match"
    save_blueprint_v2(unsafe_child, unsafe_child_path)
    unsafe_audit, unsafe_run = _run_once(unsafe_root, registry, enable=True)
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "unauthorized_nodespec_rejected",
            "any watcher/monitor NodeSpec outside the exact v0.1 allowlist fails closed",
            (not unsafe_run.ok)
            and (not unsafe_audit.ok)
            and "SUBBLUEPRINT_LIMITED_RUNTIME_UNSAFE_NODE" in unsafe_run.error,
            unsafe_run.error,
            unsafe_audit,
            unsafe_run,
        )
    )

    stale = _stale_bus_facts()
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "stale_ttl_rejected",
            "DetectionBus TTL remains authoritative inside the limited contract",
            bool(stale.get("stale_rejected")),
            "" if stale.get("stale_rejected") else "stale event unexpectedly remained active",
            facts=stale,
        )
    )

    for injection, expected_state in (
        ("cancel_at_leaf_node", "cancelled"),
        ("stop_at_leaf_node", "stopped"),
        ("timeout_at_leaf_node", "timeout"),
    ):
        control_audit, control_run = _run_once(
            root, registry, enable=True, control_injection=injection
        )
        _events, control_scopes, control_empty = _collect_call_facts(control_run)
        result.scenarios.append(
            SubBlueprintWatcherMonitorScenario(
                f"{expected_state}_cleanup",
                f"{expected_state} unwinds the child call and disposes every temporary monitor scope",
                bool(
                    control_audit.ok
                    and not control_run.ok
                    and control_run.run_state == expected_state
                    and control_run.subblueprint_call_stack_empty
                    and control_empty
                    and control_scopes
                    and all(item.get("scope_disposed") for item in control_scopes)
                    and all(
                        int(item.get("live_unacked_claim_count_after_cleanup", 0) or 0) == 0
                        for item in control_scopes
                    )
                ),
                control_run.error,
                control_audit,
                control_run,
                {"injection": injection, "scope_count": len(control_scopes)},
            )
        )

    plan = compile_controlled_subblueprint_project(root, registry, max_depth=8)
    original_op = plan.nodes[0].op
    plan.nodes[0].op = "monitor_wait_event"
    op_run = run_minimal_runtime_plan(
        plan,
        max_steps=8,
        self_check=False,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        subblueprint_runtime_execution_foundation=True,
        subblueprint_runtime_foundation_allowed_ops=SUBBLUEPRINT_WATCHER_MONITOR_SAFE_OPS,
    )
    plan.nodes[0].op = original_op
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "unauthorized_runtime_op_rejected",
            "RuntimePlan op allowlist independently rejects monitor.wait_event",
            (not op_run.ok)
            and "SUBBLUEPRINT_RUNTIME_FOUNDATION_UNSAFE_PARENT_OP" in op_run.error,
            op_run.error,
            runtime=op_run,
        )
    )

    deep_root = _create_subblueprint_watcher_monitor_deep_failure_demo(
        output / "deep_failure"
    )
    deep_audit, deep_run = _run_once(deep_root, registry, enable=True)
    deep_events, deep_scopes, deep_empty = _collect_call_facts(deep_run)
    deep_debug = dict(deep_run.subblueprint_cross_document_debug or {})
    deep_trace = list(deep_debug.get("failure_trace", []) or [])
    deepest = dict(deep_debug.get("deepest_failure_target", {}) or {})
    result.scenarios.append(
        SubBlueprintWatcherMonitorScenario(
            "deep_failure_cross_document_trace",
            "a nested watcher/monitor failure retains root-to-leaf document provenance and disposes every temporary scope",
            bool(
                deep_audit.ok
                and not deep_run.ok
                and deep_run.subblueprint_call_stack_empty
                and deep_empty
                and len(deep_trace) >= 3
                and Path(str(deepest.get("project_path", ""))).name == "leaf.json"
                and deepest.get("node_id") == "assert_fail"
                and int(deepest.get("depth", 0) or 0) >= 2
                and deep_scopes
                and all(item.get("scope_disposed") for item in deep_scopes)
                and all(item.get("claim_balance_ok") for item in deep_scopes)
                and any(
                    Path(str(item.get("current_project", ""))).name == "leaf.json"
                    and int(item.get("call_depth", 0) or 0) >= 2
                    for item in deep_events
                )
            ),
            deep_run.error,
            deep_audit,
            deep_run,
            {
                "failure_trace": deep_trace,
                "deepest_failure_target": deepest,
                "event_count": len(deep_events),
                "scope_count": len(deep_scopes),
            },
        )
    )

    result.errors = validate_subblueprint_watcher_monitor_limited_enablement(
        result, matrix=True
    )
    result.ready = not result.errors
    result.ok = result.ready
    return result


def validate_subblueprint_watcher_monitor_limited_enablement(
    result: SubBlueprintWatcherMonitorResult,
    *,
    matrix: bool = False,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_WATCHER_MONITOR_LIMITED_CONTRACT:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_CONTRACT_INVALID")
    if not result.enabled:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_FEATURE_MUST_EXIST")
    if result.default_on:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_DEFAULT_MUST_BE_OFF")
    if result.real_input_enabled:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_REAL_INPUT_MUST_BE_OFF")
    if result.real_probe_enabled:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_REAL_PROBE_MUST_BE_OFF")
    if result.persistent_stack_enabled:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_PERSISTENT_STACK_MUST_BE_OFF")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_GLOBAL_SCHEDULER_MUST_BE_OFF")
    if result.controlled_route_enabled:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_CONTROLLED_ROUTE_MUST_BE_OFF")
    if SUBBLUEPRINT_WATCHER_MONITOR_EXACT_SPECS != {
        "watcher.template_match",
        "monitor.poll_once",
    }:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_SPEC_ALLOWLIST_DRIFT")
    if SUBBLUEPRINT_WATCHER_MONITOR_EXACT_OPS != {
        "watcher_template_match",
        "monitor_poll_once",
    }:
        errors.append("SUBBLUEPRINT_WATCHER_MONITOR_OP_ALLOWLIST_DRIFT")
    for scenario in result.scenarios:
        if not scenario.passed:
            errors.append(
                f"SUBBLUEPRINT_WATCHER_MONITOR_SCENARIO_FAILED:{scenario.name}:{scenario.error or '-'}"
            )
    if matrix:
        expected = {
            "default_off_rejected",
            "safe_sync_watcher_monitor_success",
            "claim_release_after_ack_failure",
            "sibling_scope_isolation",
            "unauthorized_nodespec_rejected",
            "stale_ttl_rejected",
            "unauthorized_runtime_op_rejected",
            "cancelled_cleanup",
            "stopped_cleanup",
            "timeout_cleanup",
            "deep_failure_cross_document_trace",
        }
        names = {item.name for item in result.scenarios}
        if names != expected:
            errors.append(
                "SUBBLUEPRINT_WATCHER_MONITOR_MATRIX_INCOMPLETE:"
                + ",".join(sorted(expected - names))
            )
    return list(dict.fromkeys(errors))


def render_subblueprint_watcher_monitor_limited_enablement(
    result: SubBlueprintWatcherMonitorResult,
) -> str:
    lines = [
        "SubBlueprint Watcher / Monitor Limited Enablement v0.1",
        "=======================================================",
        f"Contract: {result.contract}",
        f"OK: {result.ok}",
        f"Ready: {result.ready}",
        f"Project: {result.project}",
        "Boundary: default_on=False real_input=False real_probe=False "
        "persistent_stack=False global_watcher_scheduler=False controlled_route=False",
        "Exact specs: " + ", ".join(sorted(SUBBLUEPRINT_WATCHER_MONITOR_EXACT_SPECS)),
        "Exact ops: " + ", ".join(sorted(SUBBLUEPRINT_WATCHER_MONITOR_EXACT_OPS)),
        "",
        "Scenarios:",
    ]
    for scenario in result.scenarios:
        lines.append(
            f"  [{'OK' if scenario.passed else 'FAILED'}] {scenario.name} — {scenario.expected}"
        )
        if scenario.error:
            lines.append(f"      error={scenario.error}")
    if result.errors:
        lines.append("")
        lines.append("Errors:")
        lines.extend(f"  - {item}" for item in result.errors)
    return "\n".join(lines) + "\n"


def write_subblueprint_watcher_monitor_limited_enablement(
    result: SubBlueprintWatcherMonitorResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_watcher_monitor_limited_enablement.json"
    text_path = output / "subblueprint_watcher_monitor_limited_enablement.txt"
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    text_path.write_text(
        render_subblueprint_watcher_monitor_limited_enablement(result),
        encoding="utf-8",
    )
    return json_path, text_path
