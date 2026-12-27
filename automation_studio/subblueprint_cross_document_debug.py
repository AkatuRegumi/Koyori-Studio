from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.runner import RuntimeRunResult

SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT = "subblueprint_cross_document_run_monitor_debug_jump_failure_trace_v0_1"
SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_ENABLED = True
SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_WATCHER_MONITOR_ENABLEMENT = False
SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_GLOBAL_WATCHER_SCHEDULER_ENABLED = False
SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_JSON = "subblueprint_cross_document_debug.json"
SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_TXT = "subblueprint_cross_document_debug.txt"


@dataclass(frozen=True)
class SubBlueprintDebugJumpTarget:
    target_id: str
    kind: str
    project_path: str
    node_id: str
    call_id: str = ""
    frame_id: str = ""
    depth: int = 0
    outcome: str = ""
    label: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SubBlueprintCrossDocumentFrame:
    sequence: int
    frame_id: str
    parent_frame_id: str
    call_id: str
    depth: int
    parent_project: str
    child_project: str
    child_project_name: str
    state: str
    outcome: str
    child_error: str
    child_visited: tuple[str, ...]
    child_last_node: str
    call_jump_target_id: str
    child_jump_target_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["child_visited"] = list(self.child_visited)
        return payload


@dataclass(frozen=True)
class SubBlueprintFailureTraceItem:
    sequence: int
    target_id: str
    kind: str
    project_path: str
    node_id: str
    call_id: str
    frame_id: str
    depth: int
    outcome: str
    error: str
    label: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SubBlueprintCrossDocumentDebugRun:
    name: str
    root_project: str
    run_ok: bool
    run_state: str
    run_error: str
    root_visited: list[str] = field(default_factory=list)
    frames: list[SubBlueprintCrossDocumentFrame] = field(default_factory=list)
    jump_targets: list[SubBlueprintDebugJumpTarget] = field(default_factory=list)
    failure_trace: list[SubBlueprintFailureTraceItem] = field(default_factory=list)
    current_context: dict[str, Any] = field(default_factory=dict)
    deepest_failure_target: dict[str, Any] = field(default_factory=dict)
    stack_empty: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def max_depth(self) -> int:
        return max((frame.depth for frame in self.frames), default=0)

    @property
    def project_count(self) -> int:
        projects = {self.root_project} if self.root_project else set()
        for frame in self.frames:
            if frame.parent_project:
                projects.add(frame.parent_project)
            if frame.child_project:
                projects.add(frame.child_project)
        return len(projects)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "name": self.name,
            "root_project": self.root_project,
            "run_ok": self.run_ok,
            "run_state": self.run_state,
            "run_error": self.run_error,
            "root_visited": list(self.root_visited),
            "project_count": self.project_count,
            "frame_count": len(self.frames),
            "max_depth": self.max_depth,
            "failure_count": len(self.failure_trace),
            "stack_empty": self.stack_empty,
            "current_context": dict(self.current_context),
            "deepest_failure_target": dict(self.deepest_failure_target),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "frames": [item.to_dict() for item in self.frames],
            "jump_targets": [item.to_dict() for item in self.jump_targets],
            "failure_trace": [item.to_dict() for item in self.failure_trace],
        }


@dataclass
class SubBlueprintCrossDocumentDebugResult:
    root_project: str
    runs: list[SubBlueprintCrossDocumentDebugRun] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT
    enabled: bool = SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_ENABLED
    real_input_enabled: bool = SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_REAL_INPUT_ENABLED
    watcher_monitor_enablement: bool = SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_WATCHER_MONITOR_ENABLEMENT
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_GLOBAL_WATCHER_SCHEDULER_ENABLED
    cross_document_debug_ready: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors and all(run.ok for run in self.runs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "cross_document_debug_ready": self.cross_document_debug_ready,
            "enabled": self.enabled,
            "real_input_enabled": self.real_input_enabled,
            "watcher_monitor_enablement": self.watcher_monitor_enablement,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "root_project": self.root_project,
            "run_count": len(self.runs),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "runs": [item.to_dict() for item in self.runs],
        }


def _resolved_path(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return str(Path(text).resolve(strict=False))


def _split_qualified_node(value: Any, expected_project: str = "") -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "::" not in text:
        return text
    project_name, node_id = text.split("::", 1)
    expected_name = Path(expected_project).name if expected_project else ""
    if not expected_name or project_name == expected_name:
        return node_id
    return node_id


def _call_target(frame: dict[str, Any]) -> SubBlueprintDebugJumpTarget:
    frame_id = str(frame.get("frame_id", "") or "")
    call_id = str(frame.get("call_id", "") or "")
    parent_project = _resolved_path(frame.get("parent_project", ""))
    depth = int(frame.get("depth", 0) or 0)
    outcome = str(frame.get("outcome", "") or "")
    error = str(frame.get("child_error", "") or "")
    return SubBlueprintDebugJumpTarget(
        target_id=f"call:{frame_id or call_id}:{depth}",
        kind="call_site",
        project_path=parent_project,
        node_id=call_id,
        call_id=call_id,
        frame_id=frame_id,
        depth=depth,
        outcome=outcome,
        label=f"{Path(parent_project).name or '-'}::{call_id or '-'}",
        error=error,
    )


def _child_target(frame: dict[str, Any]) -> SubBlueprintDebugJumpTarget | None:
    visits = frame.get("child_visited", [])
    if not isinstance(visits, list) or not visits:
        return None
    child_project = _resolved_path(frame.get("child_project", ""))
    node_id = _split_qualified_node(visits[-1], child_project)
    if not child_project or not node_id:
        return None
    frame_id = str(frame.get("frame_id", "") or "")
    call_id = str(frame.get("call_id", "") or "")
    depth = int(frame.get("depth", 0) or 0)
    outcome = str(frame.get("outcome", "") or "")
    error = str(frame.get("child_error", "") or "")
    return SubBlueprintDebugJumpTarget(
        target_id=f"child:{frame_id or call_id}:{node_id}:{depth}",
        kind="child_last_node",
        project_path=child_project,
        node_id=node_id,
        call_id=call_id,
        frame_id=frame_id,
        depth=depth + 1,
        outcome=outcome,
        label=f"{Path(child_project).name or '-'}::{node_id}",
        error=error,
    )


def build_subblueprint_cross_document_debug_run(
    result: RuntimeRunResult,
    *,
    root_project: str | Path = "",
    name: str = "runtime",
) -> SubBlueprintCrossDocumentDebugRun:
    root = _resolved_path(root_project)
    run = SubBlueprintCrossDocumentDebugRun(
        name=str(name or "runtime"),
        root_project=root,
        run_ok=bool(result.ok),
        run_state=str(result.run_state or ""),
        run_error=str(result.error or ""),
        root_visited=list(result.visited or []),
        stack_empty=bool(result.subblueprint_call_stack_empty),
    )
    active_by_depth: dict[int, str] = {}
    target_lookup: dict[str, SubBlueprintDebugJumpTarget] = {}
    failed_frames: list[tuple[dict[str, Any], SubBlueprintDebugJumpTarget, SubBlueprintDebugJumpTarget | None]] = []
    sequence = 0

    for call_result in list(result.subblueprint_call_results or []):
        frames = call_result.get("frames", []) if isinstance(call_result, dict) else []
        if not isinstance(frames, list):
            continue
        for raw in frames:
            if not isinstance(raw, dict):
                continue
            sequence += 1
            depth = max(0, int(raw.get("depth", 0) or 0))
            frame_id = str(raw.get("frame_id", "") or f"frame:{sequence}")
            parent_frame_id = active_by_depth.get(depth - 1, "") if depth else ""
            active_by_depth[depth] = frame_id
            for stale_depth in [key for key in active_by_depth if key > depth]:
                active_by_depth.pop(stale_depth, None)

            call_target = _call_target(raw)
            child_target = _child_target(raw)
            target_lookup.setdefault(call_target.target_id, call_target)
            if child_target is not None:
                target_lookup.setdefault(child_target.target_id, child_target)

            visits = raw.get("child_visited", [])
            visits_tuple = tuple(str(item) for item in visits) if isinstance(visits, list) else tuple()
            run.frames.append(SubBlueprintCrossDocumentFrame(
                sequence=sequence,
                frame_id=frame_id,
                parent_frame_id=parent_frame_id,
                call_id=str(raw.get("call_id", "") or ""),
                depth=depth,
                parent_project=_resolved_path(raw.get("parent_project", "")),
                child_project=_resolved_path(raw.get("child_project", "")),
                child_project_name=str(raw.get("child_project_name", "") or Path(str(raw.get("child_project", "") or "")).stem),
                state=str(raw.get("state", "") or ""),
                outcome=str(raw.get("outcome", "") or ""),
                child_error=str(raw.get("child_error", "") or ""),
                child_visited=visits_tuple,
                child_last_node=(child_target.node_id if child_target is not None else ""),
                call_jump_target_id=call_target.target_id,
                child_jump_target_id=(child_target.target_id if child_target is not None else ""),
            ))
            if str(raw.get("outcome", "") or "").lower() == "failure" or str(raw.get("child_error", "") or ""):
                failed_frames.append((raw, call_target, child_target))

    run.jump_targets = list(target_lookup.values())

    # Failure trace is ordered root -> deepest failing frame.  For each failing
    # frame the call-site target is authoritative; a child last-node target is
    # appended only when the child actually visited a concrete node.
    failed_frames.sort(key=lambda item: (int(item[0].get("depth", 0) or 0), str(item[0].get("frame_id", "") or "")))
    trace_targets: list[SubBlueprintDebugJumpTarget] = []
    seen_trace_locations: set[tuple[str, str]] = set()
    failed_call_locations = {
        (call_target.project_path, call_target.node_id)
        for _, call_target, _ in failed_frames
        if call_target.project_path and call_target.node_id
    }
    for _, call_target, child_target in failed_frames:
        call_location = (call_target.project_path, call_target.node_id)
        if call_location not in seen_trace_locations:
            trace_targets.append(call_target)
            seen_trace_locations.add(call_location)
        # A child last-node can be useful when execution failed inside a normal
        # child node.  When the same location is itself a deeper failed call
        # site, keep only the authoritative call-site target to avoid duplicate
        # rows for the same project/node.
        if child_target is not None:
            child_location = (child_target.project_path, child_target.node_id)
            if child_location not in failed_call_locations and child_location not in seen_trace_locations:
                trace_targets.append(child_target)
                seen_trace_locations.add(child_location)

    # If the root failed without a frame-level error, retain a root-document
    # jump target so the failure surface is still actionable.
    if not trace_targets and not result.ok and root and result.visited:
        node_id = str(result.visited[-1] or "")
        root_target = SubBlueprintDebugJumpTarget(
            target_id=f"root:{node_id}",
            kind="root_failure_node",
            project_path=root,
            node_id=node_id,
            depth=0,
            outcome="failure",
            label=f"{Path(root).name}::{node_id}",
            error=str(result.error or ""),
        )
        target_lookup.setdefault(root_target.target_id, root_target)
        run.jump_targets = list(target_lookup.values())
        trace_targets.append(root_target)

    for index, target in enumerate(trace_targets, 1):
        run.failure_trace.append(SubBlueprintFailureTraceItem(
            sequence=index,
            target_id=target.target_id,
            kind=target.kind,
            project_path=target.project_path,
            node_id=target.node_id,
            call_id=target.call_id,
            frame_id=target.frame_id,
            depth=target.depth,
            outcome=target.outcome or "failure",
            error=target.error or str(result.error or ""),
            label=target.label,
        ))

    deepest = trace_targets[-1] if trace_targets else None
    if deepest is not None:
        run.deepest_failure_target = deepest.to_dict()
        run.current_context = {
            "project_path": deepest.project_path,
            "node_id": deepest.node_id,
            "call_id": deepest.call_id,
            "frame_id": deepest.frame_id,
            "depth": deepest.depth,
            "kind": deepest.kind,
            "outcome": deepest.outcome,
        }
    elif run.frames:
        last_frame = run.frames[-1]
        target = target_lookup.get(last_frame.child_jump_target_id) or target_lookup.get(last_frame.call_jump_target_id)
        if target is not None:
            run.current_context = {
                "project_path": target.project_path,
                "node_id": target.node_id,
                "call_id": target.call_id,
                "frame_id": target.frame_id,
                "depth": target.depth,
                "kind": target.kind,
                "outcome": target.outcome,
            }
    elif root and result.visited:
        run.current_context = {
            "project_path": root,
            "node_id": str(result.visited[-1] or ""),
            "depth": 0,
            "kind": "root_last_node",
            "outcome": "success" if result.ok else "failure",
        }

    if not run.stack_empty:
        run.errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_STACK_NOT_EMPTY")
    if result.subblueprint_call_results and not run.frames:
        run.errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_FRAME_TRACE_MISSING")
    return run


def validate_subblueprint_cross_document_debug_run(
    run: SubBlueprintCrossDocumentDebugRun,
    *,
    strict_paths: bool = True,
) -> list[str]:
    errors = list(run.errors)
    if run.contract != SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_CONTRACT_INVALID")
    if not run.stack_empty:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_STACK_NOT_EMPTY")
    target_ids: set[str] = set()
    project_cache: dict[str, set[str]] = {}
    for target in run.jump_targets:
        if not target.target_id or target.target_id in target_ids:
            errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_TARGET_ID_INVALID:{target.target_id or '-'}")
        target_ids.add(target.target_id)
        if not target.project_path or not target.node_id:
            errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_TARGET_INCOMPLETE:{target.target_id}")
            continue
        if not strict_paths:
            continue
        path = Path(target.project_path)
        if not path.exists():
            errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_PROJECT_MISSING:{target.project_path}")
            continue
        if target.project_path not in project_cache:
            try:
                project_cache[target.project_path] = {node.id for node in load_blueprint_v2(path).nodes}
            except Exception as exc:
                errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_PROJECT_INVALID:{target.project_path}:{type(exc).__name__}:{exc}")
                continue
        if target.node_id not in project_cache.get(target.project_path, set()):
            errors.append(
                f"SUBBLUEPRINT_CROSS_DOCUMENT_NODE_MISSING:{target.project_path}:{target.node_id}"
            )
    for item in run.failure_trace:
        if item.target_id not in target_ids:
            errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_FAILURE_TARGET_MISSING:{item.target_id}")
    return list(dict.fromkeys(errors))


def attach_subblueprint_cross_document_debug(
    result: RuntimeRunResult,
    *,
    root_project: str | Path = "",
    name: str = "runtime",
) -> dict[str, Any]:
    run = build_subblueprint_cross_document_debug_run(result, root_project=root_project, name=name)
    result.subblueprint_cross_document_debug = run.to_dict()
    return result.subblueprint_cross_document_debug


def run_subblueprint_cross_document_debug_self_test(
    output_dir: str | Path,
    registry: NodeRegistry,
) -> SubBlueprintCrossDocumentDebugResult:
    # Function-level imports avoid a module cycle: the Runtime foundation uses
    # the pure builder above to attach cross-document facts to every run.
    from automation_studio.subblueprint_large_dry_run_project_closure import (
        run_subblueprint_large_dry_run_project_closure_self_test,
    )

    closure = run_subblueprint_large_dry_run_project_closure_self_test(
        Path(output_dir) / "project",
        registry,
    )
    root = Path(closure.project).resolve(strict=False)
    success_runtime: RuntimeRunResult | None = None
    failure_runtime: RuntimeRunResult | None = None
    for scenario in closure.scenarios:
        if scenario.name == "large_success_run_1":
            success_runtime = scenario.runtime
        elif scenario.name == "deep_failure_contained":
            failure_runtime = scenario.runtime
    result = SubBlueprintCrossDocumentDebugResult(root_project=str(root.resolve(strict=False)))
    if success_runtime is None or failure_runtime is None:
        result.errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_SELF_TEST_RUNTIME_MISSING")
        return result

    success = build_subblueprint_cross_document_debug_run(
        success_runtime,
        root_project=root,
        name="large_success",
    )
    failure = build_subblueprint_cross_document_debug_run(
        failure_runtime,
        root_project=root,
        name="deep_failure",
    )
    success.errors = validate_subblueprint_cross_document_debug_run(success, strict_paths=True)
    failure.errors = validate_subblueprint_cross_document_debug_run(failure, strict_paths=True)
    result.runs = [success, failure]

    if len(success.frames) != 7:
        result.errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_SUCCESS_FRAME_COUNT:{len(success.frames)}")
    if success.failure_trace:
        result.errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_SUCCESS_FAILURE_TRACE_NOT_EMPTY")
    if success.project_count != 8:
        result.errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_SUCCESS_PROJECT_COUNT:{success.project_count}")
    if len(failure.frames) != 4:
        result.errors.append(f"SUBBLUEPRINT_CROSS_DOCUMENT_FAILURE_FRAME_COUNT:{len(failure.frames)}")
    if not failure.failure_trace:
        result.errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_FAILURE_TRACE_EMPTY")
    deepest = failure.deepest_failure_target
    if Path(str(deepest.get("project_path", ""))).name != "stage_b.json" or deepest.get("node_id") != "call_leaf_b2":
        result.errors.append(
            "SUBBLUEPRINT_CROSS_DOCUMENT_DEEPEST_FAILURE_INVALID:"
            f"{deepest.get('project_path', '-') }::{deepest.get('node_id', '-')}"
        )
    if not success.stack_empty or not failure.stack_empty:
        result.errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_SELF_TEST_STACK_NOT_EMPTY")

    result.errors = list(dict.fromkeys(result.errors + success.errors + failure.errors))
    result.cross_document_debug_ready = not result.errors
    return result


def validate_subblueprint_cross_document_debug(
    result: SubBlueprintCrossDocumentDebugResult,
) -> list[str]:
    errors = list(result.errors)
    if result.contract != SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_RESULT_CONTRACT_INVALID")
    if not result.enabled:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_MUST_BE_ENABLED")
    if result.real_input_enabled:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_REAL_INPUT_MUST_BE_DISABLED")
    if result.watcher_monitor_enablement:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_WATCHER_MONITOR_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_GLOBAL_WATCHER_MUST_BE_DISABLED")
    if len(result.runs) < 2:
        errors.append("SUBBLUEPRINT_CROSS_DOCUMENT_RUN_MATRIX_INCOMPLETE")
    for run in result.runs:
        errors.extend(validate_subblueprint_cross_document_debug_run(run, strict_paths=True))
    return list(dict.fromkeys(errors))


def render_subblueprint_cross_document_debug(result: SubBlueprintCrossDocumentDebugResult) -> str:
    lines = [
        "SubBlueprint Cross-document Run Monitor / Debug Jump / Failure Trace v0.1",
        "=========================================================================",
        f"Contract: {result.contract}",
        f"OK: {result.ok}",
        f"Ready: {result.cross_document_debug_ready}",
        f"Root project: {result.root_project}",
        f"Runs: {len(result.runs)}",
        f"Real input enabled: {result.real_input_enabled}",
        f"Watcher/Monitor enablement: {result.watcher_monitor_enablement}",
        f"Global Watcher Scheduler: {result.global_watcher_scheduler_enabled}",
    ]
    for run in result.runs:
        lines.extend([
            "",
            f"[{run.name}] run_ok={run.run_ok} trace_ok={run.ok} state={run.run_state or '-'}",
            f"  projects={run.project_count} frames={len(run.frames)} max_depth={run.max_depth} failures={len(run.failure_trace)} stack_empty={run.stack_empty}",
            f"  root_path={' -> '.join(run.root_visited) if run.root_visited else '-'}",
        ])
        for frame in run.frames:
            lines.append(
                "  " + "  " * frame.depth
                + f"- depth={frame.depth} {Path(frame.parent_project).name}::{frame.call_id}"
                + f" -> {Path(frame.child_project).name} outcome={frame.outcome or '-'} state={frame.state or '-'}"
            )
        if run.failure_trace:
            lines.append("  Failure trace:")
            for item in run.failure_trace:
                lines.append(
                    f"    {item.sequence}. depth={item.depth} {item.label} kind={item.kind} error={item.error or '-'}"
                )
            deepest = run.deepest_failure_target
            lines.append(
                f"  Deepest failure: {deepest.get('project_path', '-')}::{deepest.get('node_id', '-')}"
            )
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    if result.warnings:
        lines.extend(["", "Warnings:"] + [f"  - {item}" for item in result.warnings])
    return "\n".join(lines) + "\n"


def write_subblueprint_cross_document_debug(
    result: SubBlueprintCrossDocumentDebugResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    base = Path(output_dir)
    base.mkdir(parents=True, exist_ok=True)
    json_path = base / SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_JSON
    text_path = base / SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_TXT
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_subblueprint_cross_document_debug(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_CONTRACT",
    "SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_ENABLED",
    "SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_JSON",
    "SUBBLUEPRINT_CROSS_DOCUMENT_DEBUG_TXT",
    "SubBlueprintDebugJumpTarget",
    "SubBlueprintCrossDocumentFrame",
    "SubBlueprintFailureTraceItem",
    "SubBlueprintCrossDocumentDebugRun",
    "SubBlueprintCrossDocumentDebugResult",
    "build_subblueprint_cross_document_debug_run",
    "attach_subblueprint_cross_document_debug",
    "run_subblueprint_cross_document_debug_self_test",
    "validate_subblueprint_cross_document_debug_run",
    "validate_subblueprint_cross_document_debug",
    "render_subblueprint_cross_document_debug",
    "write_subblueprint_cross_document_debug",
]
