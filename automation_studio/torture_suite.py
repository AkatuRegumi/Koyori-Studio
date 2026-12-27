from __future__ import annotations

import gc
import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time
import tracemalloc
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Group,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    Position,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan, run_minimal_runtime_plan
from automation_studio.ui_qt.documents.manager import DocumentManager
from automation_studio.subblueprint_long_run_stability import (
    run_subblueprint_long_run_stability,
    validate_subblueprint_long_run_stability,
)
from automation_studio.ocr_watcher_monitor_stability import (
    run_ocr_watcher_monitor_stability_matrix,
    validate_ocr_watcher_monitor_stability,
)


TORTURE_SUITE_SCHEMA = "automation_studio_torture_suite_v0_1"
TORTURE_OPERATION_LOG_SCHEMA = "automation_studio_torture_operation_log_v0_1"
TORTURE_REPORT_JSON = "torture_test_report.json"
TORTURE_REPORT_TEXT = "torture_test_report.txt"
TORTURE_OPERATION_LOG = "torture_operations.jsonl"


@dataclass(frozen=True, slots=True)
class TortureProfile:
    name: str
    blueprint_nodes: int
    blueprint_roundtrips: int
    document_operations: int
    runtime_runs: int
    fault_cycles: int
    subblueprint_cycles: int
    ui_operations: int
    memory_growth_limit_mb: int


PROFILES: dict[str, TortureProfile] = {
    "smoke": TortureProfile("smoke", 24, 2, 40, 8, 2, 6, 12, 192),
    "quick": TortureProfile("quick", 500, 10, 5_000, 2_000, 30, 250, 2_000, 1024),
    "full": TortureProfile("full", 2_000, 30, 30_000, 20_000, 100, 2_000, 10_000, 2048),
    "soak": TortureProfile("soak", 5_000, 100, 200_000, 200_000, 500, 20_000, 100_000, 4096),
    "ui": TortureProfile("ui", 64, 2, 1_000, 10, 5, 12, 10_000, 2048),
    "runtime": TortureProfile("runtime", 2_000, 10, 1_000, 100_000, 30, 2_000, 0, 2048),
    "fault": TortureProfile("fault", 100, 2, 1_000, 100, 1_000, 500, 0, 1024),
}


@dataclass(slots=True)
class ProcessSample:
    timestamp: float
    rss_bytes: int
    thread_count: int
    handle_count: int | None
    gc_object_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TortureScenarioResult:
    name: str
    ok: bool
    elapsed_ms: int
    operations: int = 0
    detail: str = ""
    error: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TortureSuiteResult:
    profile: str
    seed: int
    started_at: str
    finished_at: str
    elapsed_ms: int
    ok: bool
    qt_requested: bool
    qt_executed: bool
    qt_skip_reason: str
    scenarios: list[TortureScenarioResult]
    baseline: ProcessSample
    final: ProcessSample
    peak_rss_bytes: int
    tracemalloc_peak_bytes: int
    operation_count: int
    output_dir: str
    schema_version: str = TORTURE_SUITE_SCHEMA

    @property
    def failed_scenarios(self) -> list[TortureScenarioResult]:
        return [item for item in self.scenarios if not item.ok]

    @property
    def memory_growth_bytes(self) -> int:
        return max(0, int(self.final.rss_bytes) - int(self.baseline.rss_bytes))

    @property
    def thread_growth(self) -> int:
        return int(self.final.thread_count) - int(self.baseline.thread_count)

    @property
    def handle_growth(self) -> int | None:
        if self.baseline.handle_count is None or self.final.handle_count is None:
            return None
        return int(self.final.handle_count) - int(self.baseline.handle_count)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["memory_growth_bytes"] = self.memory_growth_bytes
        data["thread_growth"] = self.thread_growth
        data["handle_growth"] = self.handle_growth
        data["failed_scenarios"] = [item.name for item in self.failed_scenarios]
        return data


class OperationRecorder:
    def __init__(self, path: Path, seed: int) -> None:
        self.path = path
        self.seed = int(seed)
        self.count = 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("w", encoding="utf-8")

    def record(self, scenario: str, action: str, **payload: Any) -> None:
        self.count += 1
        item = {
            "schema_version": TORTURE_OPERATION_LOG_SCHEMA,
            "index": self.count,
            "seed": self.seed,
            "scenario": str(scenario),
            "action": str(action),
            "payload": payload,
        }
        self._handle.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
        if self.count % 100 == 0:
            self._handle.flush()

    def flush(self) -> None:
        if not self._handle.closed:
            self._handle.flush()

    def close(self) -> None:
        if not self._handle.closed:
            self.flush()
            self._handle.close()

    def __enter__(self) -> "OperationRecorder":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _rss_bytes() -> int:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            process = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                process, ctypes.byref(counters), counters.cb
            ):
                return int(counters.WorkingSetSize)
        except Exception:
            return 0
    proc_statm = Path("/proc/self/statm")
    if proc_statm.exists():
        try:
            resident_pages = int(proc_statm.read_text(encoding="ascii").split()[1])
            return resident_pages * int(os.sysconf("SC_PAGE_SIZE"))
        except Exception:
            pass
    try:
        import resource

        value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        return value if sys.platform == "darwin" else value * 1024
    except Exception:
        return 0


def _handle_count() -> int | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        count = wintypes.DWORD()
        get_current_process = ctypes.windll.kernel32.GetCurrentProcess
        get_current_process.restype = wintypes.HANDLE
        get_count = ctypes.windll.kernel32.GetProcessHandleCount
        get_count.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        get_count.restype = wintypes.BOOL
        if get_count(get_current_process(), ctypes.byref(count)):
            return int(count.value)
    except Exception:
        return None
    return None


def sample_process() -> ProcessSample:
    return ProcessSample(
        timestamp=time.time(),
        rss_bytes=_rss_bytes(),
        thread_count=threading.active_count(),
        handle_count=_handle_count(),
        gc_object_count=len(gc.get_objects()),
    )


def _safe_slug(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in text)


def build_linear_stress_project(node_count: int, seed: int) -> BlueprintV2Project:
    """Build a large deterministic, valid and fully predictable RuntimePlan graph."""

    count = max(1, int(node_count))
    rng = random.Random(int(seed))
    nodes: list[BlueprintV2Node] = [
        BlueprintV2Node("start", "core.start", "开始", Position(0, 0))
    ]
    edges: list[BlueprintV2Edge] = []
    groups: list[BlueprintV2Group] = []
    resources: list[BlueprintV2Resource] = []
    previous = "start"

    for index in range(count):
        node_id = f"stress_{index:05d}"
        is_wait = index % 11 == 5
        spec = "core.wait" if is_wait else "core.log"
        params = {"seconds": 0.0} if is_wait else {"message": f"stress:{seed}:{index}:{rng.randrange(1_000_000)}"}
        x = 260.0 * (index % 8)
        y = 130.0 * (index // 8)
        nodes.append(BlueprintV2Node(node_id, spec, f"压力节点 {index + 1}", Position(x, y), params))
        edges.append(
            BlueprintV2Edge(
                f"edge_{index:05d}", "exec", previous, "success", node_id, "exec_in"
            )
        )
        previous = node_id

        if index % 64 == 0:
            resources.append(
                BlueprintV2Resource(
                    id=f"metadata_{index:05d}",
                    resource_type="torture.metadata",
                    name=f"压力元数据 {index}",
                    value={"seed": seed, "index": index, "unicode": "奴隶酱_压力测试"},
                )
            )
        if index % 96 == 0:
            start_index = index
            group_node_ids = [f"stress_{item:05d}" for item in range(start_index, min(count, start_index + 32))]
            groups.append(
                BlueprintV2Group(
                    id=f"group_{index:05d}",
                    title=f"压力分组 {index // 96 + 1}",
                    position=Position(x - 20, y - 40),
                    width=2_100,
                    height=600,
                    node_ids=group_node_ids,
                )
            )

    return BlueprintV2Project(
        name=f"Torture Linear Stress {count}",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        resources=resources,
        groups=groups,
        settings={
            "torture_suite": TORTURE_SUITE_SCHEMA,
            "seed": int(seed),
            "expected_visited": count + 1,
        },
        meta={"generated_by": "automation_studio.torture_suite"},
    )


def _assert_document_invariants(manager: DocumentManager) -> None:
    documents = manager.documents
    ids = [item.document_id for item in documents]
    if len(ids) != len(set(ids)):
        raise AssertionError("duplicate document_id detected")
    paths = [item.canonical_path for item in documents if item.canonical_path]
    if len(paths) != len(set(paths)):
        raise AssertionError("duplicate canonical document path detected")
    if documents and manager.active_document_id not in set(ids):
        raise AssertionError("active document is not part of the workspace")
    if not documents and manager.active_document_id:
        raise AssertionError("empty workspace still has an active document")


def _scenario_blueprint_roundtrip(
    profile: TortureProfile,
    seed: int,
    work_dir: Path,
    recorder: OperationRecorder,
) -> TortureScenarioResult:
    started = time.perf_counter()
    registry = default_registry()
    total_ops = 0
    peak_nodes = 0
    for cycle in range(profile.blueprint_roundtrips):
        cycle_seed = seed + cycle * 7919
        node_count = max(8, profile.blueprint_nodes + (cycle % 3) * max(1, profile.blueprint_nodes // 8))
        peak_nodes = max(peak_nodes, node_count)
        project = build_linear_stress_project(node_count, cycle_seed)
        path = work_dir / f"roundtrip_{cycle:04d}.blueprint_v2.json"
        recorder.record("blueprint_roundtrip", "save", cycle=cycle, nodes=len(project.nodes), path=str(path))
        save_blueprint_v2(project, path)
        loaded = load_blueprint_v2(path)
        validation = validate_blueprint_v2(loaded, registry)
        if not validation.ok:
            raise AssertionError("roundtrip validation failed: " + "; ".join(validation.errors[:5]))
        plan = compile_blueprint_v2_to_runtime_plan(loaded, registry)
        result = run_minimal_runtime_plan(
            plan,
            max_steps=len(loaded.nodes) + 5,
            self_check=True,
            skip_wait=True,
        )
        if not result.ok:
            raise AssertionError(f"runtime failed in cycle {cycle}: {result.error}")
        if result.visited != [item.id for item in loaded.nodes]:
            raise AssertionError(f"runtime visit order mismatch in cycle {cycle}")
        second_path = work_dir / f"roundtrip_{cycle:04d}.second.blueprint_v2.json"
        save_blueprint_v2(loaded, second_path)
        if json.loads(path.read_text(encoding="utf-8")) != json.loads(second_path.read_text(encoding="utf-8")):
            raise AssertionError(f"serialization changed after roundtrip cycle {cycle}")
        total_ops += len(loaded.nodes) + len(loaded.edges) + 5
    elapsed = int((time.perf_counter() - started) * 1000)
    return TortureScenarioResult(
        "blueprint_roundtrip",
        True,
        elapsed,
        total_ops,
        detail=f"{profile.blueprint_roundtrips} cycles, peak nodes={peak_nodes}",
        metrics={"cycles": profile.blueprint_roundtrips, "peak_nodes": peak_nodes},
    )


def _scenario_document_lifecycle(
    profile: TortureProfile,
    seed: int,
    work_dir: Path,
    recorder: OperationRecorder,
) -> TortureScenarioResult:
    started = time.perf_counter()
    rng = random.Random(seed ^ 0xD0C0A11)
    manager = DocumentManager()
    created = 0
    closed = 0
    reordered = 0
    dedup_hits = 0
    aliases: dict[str, str] = {}

    def alias(document: Any) -> str:
        if document.document_id not in aliases:
            aliases[document.document_id] = f"doc_{len(aliases) + 1:05d}"
        return aliases[document.document_id]

    def new_project(index: int) -> BlueprintV2Project:
        return build_linear_stress_project(4 + index % 7, seed + index)

    first = manager.add_document(new_project(0), dirty=False)
    recorder.record("document_lifecycle", "add_unsaved", document_id=alias(first))
    _assert_document_invariants(manager)

    for step in range(profile.document_operations):
        action = rng.choice(("add", "activate", "dirty", "path", "dedup", "reorder", "close"))
        documents = list(manager.documents)
        if action == "add" or not documents:
            created += 1
            document = manager.add_document(new_project(created), dirty=bool(created % 2))
            recorder.record("document_lifecycle", "add", step=step, document_id=alias(document))
        elif action == "activate":
            document = rng.choice(documents)
            manager.activate(document.document_id)
            recorder.record("document_lifecycle", "activate", step=step, document_id=alias(document))
        elif action == "dirty":
            document = rng.choice(documents)
            document.dirty = not document.dirty
            recorder.record("document_lifecycle", "toggle_dirty", step=step, document_id=alias(document), dirty=document.dirty)
        elif action == "path":
            candidates = [item for item in documents if item.project_path is None]
            if candidates:
                document = rng.choice(candidates)
                path = work_dir / "documents" / f"doc_{created}_{step}.blueprint_v2.json"
                save_blueprint_v2(document.project, path)
                manager.set_path(document.document_id, path)
                recorder.record("document_lifecycle", "set_path", step=step, document_id=alias(document), path=str(path))
        elif action == "dedup":
            candidates = [item for item in documents if item.project_path is not None]
            if candidates:
                source = rng.choice(candidates)
                before = len(manager)
                returned = manager.add_document(new_project(step + 10_000), project_path=source.project_path)
                if returned.document_id != source.document_id or len(manager) != before:
                    raise AssertionError("document path de-duplication failed")
                dedup_hits += 1
                recorder.record("document_lifecycle", "dedup", step=step, document_id=alias(source))
        elif action == "reorder" and len(documents) > 1:
            ids = [item.document_id for item in documents]
            rng.shuffle(ids)
            manager.reorder(ids)
            reordered += 1
            recorder.record("document_lifecycle", "reorder", step=step, document_ids=[aliases[item] for item in ids])
        elif action == "close" and len(documents) > 1:
            document = rng.choice(documents)
            manager.close(document.document_id)
            closed += 1
            recorder.record("document_lifecycle", "close", step=step, document_id=alias(document))
        _assert_document_invariants(manager)

    elapsed = int((time.perf_counter() - started) * 1000)
    return TortureScenarioResult(
        "document_lifecycle",
        True,
        elapsed,
        profile.document_operations,
        detail=f"created={created + 1}, closed={closed}, reordered={reordered}, dedup={dedup_hits}",
        metrics={
            "created": created + 1,
            "closed": closed,
            "reordered": reordered,
            "dedup_hits": dedup_hits,
            "remaining": len(manager),
        },
    )


def _scenario_runtime_soak(
    profile: TortureProfile,
    seed: int,
    work_dir: Path,
    recorder: OperationRecorder,
) -> TortureScenarioResult:
    started = time.perf_counter()
    registry = default_registry()
    project = build_linear_stress_project(min(64, max(12, profile.blueprint_nodes // 6)), seed ^ 0x52554E)
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    expected = [item.id for item in project.nodes]
    initial_threads = threading.active_count()
    for index in range(profile.runtime_runs):
        result = run_minimal_runtime_plan(
            plan,
            max_steps=len(project.nodes) + 5,
            self_check=True,
            skip_wait=True,
        )
        if not result.ok or result.visited != expected:
            raise AssertionError(f"runtime soak mismatch at run {index}: {result.error}")
        if index % max(1, profile.runtime_runs // 50) == 0:
            recorder.record("runtime_soak", "run", run=index, visited=len(result.visited))
    gc.collect()
    final_threads = threading.active_count()
    if final_threads > initial_threads + 2:
        raise AssertionError(f"runtime soak leaked threads: {initial_threads} -> {final_threads}")
    elapsed = int((time.perf_counter() - started) * 1000)
    return TortureScenarioResult(
        "runtime_soak",
        True,
        elapsed,
        profile.runtime_runs,
        detail=f"runs={profile.runtime_runs}, nodes/run={len(project.nodes)}",
        metrics={
            "runs": profile.runtime_runs,
            "nodes_per_run": len(project.nodes),
            "thread_delta": final_threads - initial_threads,
        },
    )


def _scenario_fault_injection(
    profile: TortureProfile,
    seed: int,
    work_dir: Path,
    recorder: OperationRecorder,
) -> TortureScenarioResult:
    started = time.perf_counter()
    registry = default_registry()
    caught = 0
    cases = (
        "truncated_json",
        "unknown_spec",
        "duplicate_node",
        "missing_entry",
        "missing_edge_target",
        "undeclared_param",
    )
    base = build_linear_stress_project(8, seed ^ 0xFA017)
    for cycle in range(profile.fault_cycles):
        for case in cases:
            recorder.record("fault_injection", case, cycle=cycle)
            if case == "truncated_json":
                path = work_dir / f"fault_truncated_{cycle}.json"
                path.write_text('{"schema":"blueprint_v2",', encoding="utf-8")
                try:
                    load_blueprint_v2(path)
                except Exception:
                    caught += 1
                else:
                    raise AssertionError("truncated JSON was accepted")
                continue
            project = deepcopy(base)
            if case == "unknown_spec":
                project.nodes[1].spec = "unknown.torture.node"
            elif case == "duplicate_node":
                project.nodes.append(deepcopy(project.nodes[1]))
            elif case == "missing_entry":
                project.entry_node = "missing_entry"
            elif case == "missing_edge_target":
                project.edges[0].dst_node = "missing_target"
            elif case == "undeclared_param":
                project.nodes[1].params["legacy_next"] = "forbidden"
            validation = validate_blueprint_v2(project, registry)
            if validation.ok:
                raise AssertionError(f"fault case was not rejected: {case}")
            caught += 1
    elapsed = int((time.perf_counter() - started) * 1000)
    expected = profile.fault_cycles * len(cases)
    return TortureScenarioResult(
        "fault_injection",
        caught == expected,
        elapsed,
        expected,
        detail=f"rejected={caught}/{expected}",
        metrics={"rejected": caught, "expected": expected},
    )


def _scenario_subblueprint_long_run(
    profile: TortureProfile,
    seed: int,
    work_dir: Path,
    recorder: OperationRecorder,
) -> TortureScenarioResult:
    started = time.perf_counter()
    registry = default_registry()
    result = run_subblueprint_long_run_stability(
        work_dir / "subblueprint_long_run",
        registry,
        cycles=max(6, int(profile.subblueprint_cycles)),
        seed=int(seed) ^ 0x5B1355,
        operation_recorder=lambda action, payload: recorder.record(
            "subblueprint_long_run", action, **dict(payload)
        ),
    )
    errors = validate_subblueprint_long_run_stability(result)
    if errors:
        raise AssertionError("; ".join(errors))
    elapsed = int((time.perf_counter() - started) * 1000)
    return TortureScenarioResult(
        "subblueprint_long_run",
        result.ok,
        elapsed,
        result.cycles,
        detail=(
            f"cycles={result.cycles}, source_immutable={result.source_immutable}, "
            f"stack_empty={result.call_stack_empty}, claims_balanced={result.claim_ledger_balanced}"
        ),
        metrics={
            "cycles": result.cycles,
            "source_immutable": result.source_immutable,
            "call_stack_empty": result.call_stack_empty,
            "temporary_monitor_state_empty": result.temporary_monitor_state_empty,
            "temporary_input_state_empty": result.temporary_input_state_empty,
            "claim_ledger_balanced": result.claim_ledger_balanced,
            "thread_delta": result.thread_delta,
            "contract": result.contract,
        },
    )


def _scenario_ocr_watcher_long_run(
    profile: TortureProfile,
    seed: int,
    work_dir: Path,
    recorder: OperationRecorder,
) -> TortureScenarioResult:
    started = time.perf_counter()
    cycles = max(12, min(int(profile.subblueprint_cycles), 1000))
    result = run_ocr_watcher_monitor_stability_matrix(cycles=cycles)
    # Replay identity must contain only seed/step-driven values. Backend callback
    # counts are intentionally excluded because cooperative polling and timeout
    # cleanup observe wall-clock scheduling and may vary by one callback across
    # otherwise identical runs. Detailed reports still retain those diagnostics.
    replay_runs = sum(
        int(item.runs)
        for item in result.scenarios
        if item.name != "read_only_no_thread_or_input_expansion"
    )
    recorder.record(
        "ocr_watcher_long_run",
        "completed",
        cycles=cycles,
        replay_runs=replay_runs,
        scenario_count=len(result.scenarios),
        ok=result.ok,
        backend_initializations=result.backend_initializations,
        backend_failures=result.backend_failures,
        recoveries=result.recoveries,
        thread_delta=result.thread_delta,
    )
    errors = validate_ocr_watcher_monitor_stability(result)
    elapsed_ms = int((time.perf_counter() - started) * 1000.0)
    report_dir = work_dir / "ocr_watcher_long_run"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "ocr_watcher_long_run.json").write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return TortureScenarioResult(
        "ocr_watcher_long_run",
        bool(result.ok and not errors),
        elapsed_ms,
        operations=int(replay_runs),
        detail=(
            f"cycles={cycles}, replay_runs={replay_runs}, observed_calls={result.backend_calls}, "
            f"init={result.backend_initializations}, failures={result.backend_failures}, "
            f"recoveries={result.recoveries}, threads={result.thread_delta}"
        ),
        error="; ".join(errors),
        metrics=result.to_dict(),
    )


def _assert_final_shell_center_geometry(window: object, *, context: str) -> None:
    """Fail closed when the document workspace leaves the final shell center region.

    Child geometry is expressed in the parent coordinate space.  Comparing the
    center child with the entire Top/Left/Center/Right/Bottom shell mixes two
    coordinate spaces and is invalid after V4.283.
    """

    shell = getattr(window, "final_workbench_shell", None)
    workspace = getattr(window, "document_workspace", None)
    center = getattr(shell, "center_region", None) if shell is not None else None
    if shell is None or workspace is None or center is None:
        raise AssertionError(f"final shell center geometry unavailable at {context}")
    if workspace.parentWidget() is not center:
        raise AssertionError(f"document workspace left final shell center at {context}")
    expected = center.contentsRect()
    actual = workspace.geometry()
    if actual != expected:
        raise AssertionError(
            f"document workspace does not fill final shell center at {context}: "
            f"actual={actual!r}, expected={expected!r}"
        )


def _prepare_qt_torture_window_close(window: Any) -> None:
    """Prepare a torture window for a non-interactive, modal-free close.

    The torture harness must exercise the real WorkspaceDocument dirty contract,
    not bypass it with a writable ``dirty`` flag.  A dirty formal workspace is
    saved through its public API.  A dirty pathless workspace is legal only for
    the product's ephemeral projection; any other pathless dirty workspace is a
    fixture error.  Blueprint documents are then marked clean because this
    disposable subprocess intentionally discards its synthetic edits.
    """

    workspace_document = window._current_workspace_document()
    if workspace_document is not None and workspace_document.dirty:
        if workspace_document.workspace_path is not None:
            workspace_document.save()
        elif not window._workspace_projection_ephemeral:
            raise AssertionError(
                "dirty pathless workspace must be the ephemeral projection"
            )
    for document in window.document_manager.documents:
        document.dirty = False
    window.dirty = False




def _process_qt_events_for_torture(app: Any, *, phase: str, slice_ms: int = 75) -> None:
    """Pump one bounded Qt event slice for the synthetic torture subprocess.

    ``QApplication.processEvents()`` without a time bound implicitly requires the
    posted-event queue to become globally quiescent before the harness can make
    progress.  That is stronger than the product UI contract: a real Qt event
    loop is allowed to keep producing layout/paint/deferred work while remaining
    responsive.  It can also deadlock an offscreen smoke test if a callback opens
    a modal dialog.

    The torture harness therefore processes a bounded event slice and installs a
    short-lived modal guard.  An unexpected modal is rejected so the nested event
    loop can unwind, then surfaced as a deterministic assertion instead of a
    90-second outer-watchdog timeout.  This helper is test-harness-only and does
    not alter product event-loop behavior.
    """

    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    unexpected_modals: list[str] = []

    def reject_unexpected_modal() -> None:
        modal = QApplication.activeModalWidget()
        if modal is None:
            return
        try:
            title = str(modal.windowTitle() or "")
        except RuntimeError:
            title = "<deleted>"
        detail = f"{type(modal).__name__}(title={title!r})"
        if detail not in unexpected_modals:
            unexpected_modals.append(detail)
        try:
            reject = getattr(modal, "reject", None)
            if callable(reject):
                reject()
            else:
                modal.close()
        except RuntimeError:
            pass

    guard = QTimer()
    guard.setInterval(10)
    guard.timeout.connect(reject_unexpected_modal)
    guard.start()
    try:
        app.processEvents(QEventLoop.AllEvents, max(1, int(slice_ms)))
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents(QEventLoop.AllEvents, max(1, int(slice_ms)))
        reject_unexpected_modal()
    finally:
        guard.stop()

    if unexpected_modals:
        raise AssertionError(
            f"unexpected modal during Qt torture event pump ({phase}): "
            + ", ".join(unexpected_modals)
        )


def _close_and_delete_qt_torture_window(window: Any, app: Any) -> None:
    """Close and fully delete one synthetic MainWindow without modal UI."""

    from shiboken6 import isValid as is_qt_object_valid

    if not is_qt_object_valid(window):
        return
    _prepare_qt_torture_window_close(window)
    window.close()
    _process_qt_events_for_torture(app, phase="window_close")
    if window.isVisible():
        raise AssertionError("Qt torture window refused non-interactive close")
    window.deleteLater()
    _process_qt_events_for_torture(app, phase="window_delete")


def _scenario_qt_monkey(
    profile: TortureProfile,
    seed: int,
    work_dir: Path,
    recorder: OperationRecorder,
) -> TortureScenarioResult:
    started = time.perf_counter()
    if profile.ui_operations <= 0:
        return TortureScenarioResult("qt_ui_monkey", True, 0, 0, detail="profile disables Qt scenario")
    try:
        # Publish a progress boundary before importing/constructing Qt so the
        # parent watchdog can distinguish slow startup from a dead child.
        recorder.flush()
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QEvent, QSettings
        from PySide6.QtWidgets import QApplication
        from shiboken6 import isValid as is_qt_object_valid
        from automation_studio.ui_qt.main_window import ModularShellWindow
    except Exception as exc:
        raise RuntimeError(f"PySide6 unavailable: {exc}") from exc

    settings_dir = work_dir / "qt_settings"
    settings_dir.mkdir(parents=True, exist_ok=True)
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(settings_dir))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    app = QApplication.instance() or QApplication([])
    window = ModularShellWindow()
    window.resize(1280, 760)
    window.show()
    _process_qt_events_for_torture(app, phase="initial_show")
    rng = random.Random(seed ^ 0x517517)
    panel_keys = list(window.overlay_workbench.panel_keys())
    errors: list[str] = []
    max_documents = 0
    primary_closed = False

    def invariant(step: int) -> None:
        nonlocal max_documents
        max_documents = max(max_documents, len(window.document_manager))
        _assert_final_shell_center_geometry(window, context=f"UI step {step}")
        if window.document_manager.active_document_id != window.document_workspace.current_document_id():
            raise AssertionError(f"active document identity diverged at UI step {step}")
        if not is_qt_object_valid(window.capture_preview_overlay):
            raise AssertionError(f"capture preview C++ object deleted at UI step {step}")
        active_canvas = window.active_document.canvas
        if active_canvas is None:
            raise AssertionError(f"active document has no canvas at UI step {step}")

    try:
        for step in range(profile.ui_operations):
            action = rng.choice(
                (
                    "new_blank",
                    "new_demo",
                    "activate",
                    "close",
                    "panel",
                    "pin",
                    "escape",
                    "capture",
                    "runtime",
                    "resize",
                    "reset",
                    "save_layout",
                )
            )
            if action == "new_blank" and len(window.document_manager) < 20:
                window.new_blank_project()
            elif action == "new_demo" and len(window.document_manager) < 20:
                window.new_minimal_demo_project()
            elif action == "activate" and len(window.document_manager) > 1:
                index = rng.randrange(window.document_workspace.count())
                window.document_workspace.setCurrentIndex(index)
            elif action == "close" and len(window.document_manager) > 1:
                documents = list(window.document_manager.documents)
                document = rng.choice(documents)
                document.dirty = False
                window.close_document(document.document_id)
            elif action == "panel" and panel_keys:
                key = rng.choice(panel_keys)
                if window.overlay_workbench.is_panel_visible(key):
                    window.overlay_workbench.hide_panel(key, animate=False)
                else:
                    window.overlay_workbench.show_panel(key, animate=False)
            elif action == "pin":
                side = rng.choice(("left", "right", "bottom"))
                window.overlay_workbench.set_side_pinned(side, not window.overlay_workbench.is_side_pinned(side))
            elif action == "escape":
                window.overlay_workbench.close_unpinned_drawers(animate=False)
            elif action == "capture":
                if window.capture_preview_overlay.isVisible():
                    window.capture_preview_overlay.hide()
                else:
                    window.show_capture_preview_overlay()
            elif action == "runtime":
                running = bool(rng.getrandbits(1))
                window.runtime_command_island.set_runtime_state(
                    running=running,
                    label="压力 Dry-run" if running else "",
                    state="running" if running else "completed",
                    current_node=f"stress_{step}" if running else "",
                )
            elif action == "resize":
                window.resize(rng.randint(720, 1900), rng.randint(560, 1100))
            elif action == "reset":
                window.reset_default_layout(persist=False, notify=False)
            elif action == "save_layout":
                window._save_workspace_layout()
            recorder.record("qt_ui_monkey", action, step=step, documents=len(window.document_manager))
            # The outer pytest uses this flushed operation log as a progress
            # heartbeat.  This keeps a deadlock watchdog without treating the
            # variable Windows offscreen wall time as a performance assertion.
            recorder.flush()
            recorder.record(
                "qt_ui_event_pump",
                "begin",
                step=step,
                ui_action=action,
            )
            recorder.flush()
            _process_qt_events_for_torture(
                app,
                phase=f"step={step} action={action}",
            )
            recorder.record(
                "qt_ui_event_pump",
                "end",
                step=step,
                ui_action=action,
            )
            recorder.flush()
            invariant(step)

        # Restart/recovery pass: persist a valid session, close the primary
        # window, inject a damaged layout payload, and verify deterministic
        # fallback creates a usable full-canvas workbench instead of an
        # invisible or corrupted startup.
        window._save_workspace_layout()
        _close_and_delete_qt_torture_window(window, app)
        primary_closed = True
        recorder.flush()
        settings.setValue("workspace/layout_schema", "damaged_torture_layout")
        settings.setValue("workspace/overlay_workbench", "{broken")
        settings.sync()
        fallback = ModularShellWindow()
        fallback.resize(1280, 760)
        fallback.show()
        _process_qt_events_for_torture(app, phase="damaged_settings_restart")
        _assert_final_shell_center_geometry(
            fallback, context="damaged settings restart"
        )
        if not is_qt_object_valid(fallback.capture_preview_overlay):
            raise AssertionError("capture preview invalid after restart fallback")
        recorder.record("qt_ui_monkey", "damaged_settings_restart", documents=len(fallback.document_manager))
        recorder.flush()
        _close_and_delete_qt_torture_window(fallback, app)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        if not primary_closed and is_qt_object_valid(window):
            _close_and_delete_qt_torture_window(window, app)

    elapsed = int((time.perf_counter() - started) * 1000)
    return TortureScenarioResult(
        "qt_ui_monkey",
        not errors,
        elapsed,
        profile.ui_operations,
        detail=f"operations={profile.ui_operations}, max_documents={max_documents}",
        metrics={"operations": profile.ui_operations, "max_documents": max_documents},
    )


def _run_scenario(
    name: str,
    callback: Callable[[], TortureScenarioResult],
) -> TortureScenarioResult:
    started = time.perf_counter()
    try:
        return callback()
    except Exception as exc:
        return TortureScenarioResult(
            name=name,
            ok=False,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            error=f"{type(exc).__name__}: {exc}",
        )


def run_torture_suite(
    *,
    profile_name: str = "quick",
    seed: int = 20260614,
    output_dir: str | Path = "runs/latest/torture",
    enable_qt: bool = True,
    require_qt: bool = False,
    overrides: dict[str, int] | None = None,
) -> TortureSuiteResult:
    if profile_name not in PROFILES:
        raise ValueError(f"unknown torture profile: {profile_name}")
    profile = PROFILES[profile_name]
    if overrides:
        values = asdict(profile)
        for key, value in overrides.items():
            if key in values and key != "name" and value is not None:
                values[key] = max(0, int(value))
        profile = TortureProfile(**values)

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    work_dir = destination / "work"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    started_wall = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    started = time.perf_counter()
    gc.collect()
    baseline = sample_process()
    peak_rss = baseline.rss_bytes
    qt_executed = False
    qt_skip_reason = ""
    scenarios: list[TortureScenarioResult] = []

    tracemalloc.start()
    with OperationRecorder(destination / TORTURE_OPERATION_LOG, seed) as recorder:
        scenarios.append(
            _run_scenario(
                "blueprint_roundtrip",
                lambda: _scenario_blueprint_roundtrip(profile, seed, work_dir, recorder),
            )
        )
        peak_rss = max(peak_rss, _rss_bytes())
        recorder.flush()
        scenarios.append(
            _run_scenario(
                "document_lifecycle",
                lambda: _scenario_document_lifecycle(profile, seed, work_dir, recorder),
            )
        )
        peak_rss = max(peak_rss, _rss_bytes())
        recorder.flush()
        scenarios.append(
            _run_scenario(
                "runtime_soak",
                lambda: _scenario_runtime_soak(profile, seed, work_dir, recorder),
            )
        )
        peak_rss = max(peak_rss, _rss_bytes())
        recorder.flush()
        scenarios.append(
            _run_scenario(
                "fault_injection",
                lambda: _scenario_fault_injection(profile, seed, work_dir, recorder),
            )
        )
        peak_rss = max(peak_rss, _rss_bytes())
        recorder.flush()
        scenarios.append(
            _run_scenario(
                "subblueprint_long_run",
                lambda: _scenario_subblueprint_long_run(
                    profile, seed, work_dir, recorder
                ),
            )
        )
        peak_rss = max(peak_rss, _rss_bytes())
        recorder.flush()
        scenarios.append(
            _run_scenario(
                "ocr_watcher_long_run",
                lambda: _scenario_ocr_watcher_long_run(
                    profile, seed, work_dir, recorder
                ),
            )
        )
        peak_rss = max(peak_rss, _rss_bytes())
        recorder.flush()

        if enable_qt and profile.ui_operations > 0:
            qt_result = _run_scenario(
                "qt_ui_monkey",
                lambda: _scenario_qt_monkey(profile, seed, work_dir, recorder),
            )
            scenarios.append(qt_result)
            qt_executed = qt_result.ok or not qt_result.error.startswith("RuntimeError: PySide6 unavailable")
            if not qt_executed:
                qt_skip_reason = qt_result.error
                if not require_qt:
                    qt_result.ok = True
                    qt_result.detail = f"skipped: {qt_skip_reason}"
                    qt_result.error = ""
            peak_rss = max(peak_rss, _rss_bytes())
        elif profile.ui_operations > 0:
            qt_skip_reason = "disabled by --no-qt"

        operation_count = recorder.count

    current_trace, trace_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    gc.collect()
    final = sample_process()
    peak_rss = max(peak_rss, final.rss_bytes)
    memory_growth = max(0, final.rss_bytes - baseline.rss_bytes)
    memory_limit = profile.memory_growth_limit_mb * 1024 * 1024
    resource_ok = memory_growth <= memory_limit and final.thread_count <= baseline.thread_count + 4
    if baseline.handle_count is not None and final.handle_count is not None:
        resource_ok = resource_ok and final.handle_count <= baseline.handle_count + 128
    if not resource_ok:
        scenarios.append(
            TortureScenarioResult(
                "resource_leak_guard",
                False,
                0,
                error=(
                    f"resource growth exceeded guard: memory={memory_growth} bytes "
                    f"threads={final.thread_count - baseline.thread_count} "
                    f"handles={(final.handle_count - baseline.handle_count) if final.handle_count is not None and baseline.handle_count is not None else 'n/a'}"
                ),
                metrics={"memory_limit_bytes": memory_limit},
            )
        )
    else:
        scenarios.append(
            TortureScenarioResult(
                "resource_leak_guard",
                True,
                0,
                detail="resource growth stayed within the profile guard",
                metrics={"memory_limit_bytes": memory_limit, "tracemalloc_current_bytes": current_trace},
            )
        )

    finished_wall = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    result = TortureSuiteResult(
        profile=profile.name,
        seed=int(seed),
        started_at=started_wall,
        finished_at=finished_wall,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        ok=all(item.ok for item in scenarios),
        qt_requested=bool(enable_qt and profile.ui_operations > 0),
        qt_executed=qt_executed,
        qt_skip_reason=qt_skip_reason,
        scenarios=scenarios,
        baseline=baseline,
        final=final,
        peak_rss_bytes=peak_rss,
        tracemalloc_peak_bytes=trace_peak,
        operation_count=operation_count,
        output_dir=str(destination),
    )
    write_torture_report(result, destination)
    return result


def check_torture_result(result: TortureSuiteResult) -> list[str]:
    errors: list[str] = []
    if result.schema_version != TORTURE_SUITE_SCHEMA:
        errors.append(f"unexpected schema_version: {result.schema_version}")
    if not result.scenarios:
        errors.append("no scenarios executed")
    for scenario in result.scenarios:
        if not scenario.ok:
            errors.append(f"{scenario.name}: {scenario.error or scenario.detail or 'failed'}")
    report_dir = Path(result.output_dir)
    for name in (TORTURE_REPORT_JSON, TORTURE_REPORT_TEXT, TORTURE_OPERATION_LOG):
        if not (report_dir / name).exists():
            errors.append(f"missing report artifact: {name}")
    return errors


def render_torture_report(result: TortureSuiteResult) -> str:
    lines = [
        "Automation Studio Local Torture Suite v0.1",
        "=" * 43,
        f"Schema: {result.schema_version}",
        f"Profile: {result.profile}",
        f"Seed: {result.seed}",
        f"OK: {result.ok}",
        f"Started: {result.started_at}",
        f"Finished: {result.finished_at}",
        f"Elapsed: {result.elapsed_ms / 1000:.2f}s",
        f"Operations: {result.operation_count}",
        f"Qt requested/executed: {result.qt_requested}/{result.qt_executed}",
    ]
    if result.qt_skip_reason:
        lines.append(f"Qt note: {result.qt_skip_reason}")
    lines.extend(
        [
            "",
            "Scenarios:",
        ]
    )
    for scenario in result.scenarios:
        status = "OK" if scenario.ok else "FAILED"
        summary = scenario.detail or scenario.error
        lines.append(
            f"  [{status}] {scenario.name}: {scenario.elapsed_ms}ms, operations={scenario.operations}"
            + (f" — {summary}" if summary else "")
        )
    lines.extend(
        [
            "",
            "Process metrics:",
            f"  RSS baseline/final/peak: {result.baseline.rss_bytes} / {result.final.rss_bytes} / {result.peak_rss_bytes}",
            f"  RSS growth: {result.memory_growth_bytes}",
            f"  tracemalloc peak: {result.tracemalloc_peak_bytes}",
            f"  threads baseline/final/delta: {result.baseline.thread_count} / {result.final.thread_count} / {result.thread_growth}",
            f"  handles baseline/final/delta: {result.baseline.handle_count} / {result.final.handle_count} / {result.handle_growth}",
            "",
            f"Replay: python -m automation_studio.torture_suite --profile {result.profile} --seed {result.seed} --check --print",
            f"Artifacts: {result.output_dir}",
        ]
    )
    return "\n".join(lines) + "\n"


def write_torture_report(result: TortureSuiteResult, output_dir: str | Path) -> None:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / TORTURE_REPORT_JSON).write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (destination / TORTURE_REPORT_TEXT).write_text(
        render_torture_report(result), encoding="utf-8"
    )


def load_torture_report(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Run Automation Studio local torture suite.")
    parser.add_argument("--profile", choices=tuple(PROFILES), default="smoke")
    parser.add_argument("--seed", type=int, default=20260614)
    qt_group = parser.add_mutually_exclusive_group()
    qt_group.add_argument("--require-qt", action="store_true", help="fail if Qt monkey scenarios cannot run")
    qt_group.add_argument("--no-qt", action="store_true", help="disable Qt monkey scenarios")
    parser.add_argument("--check", action="store_true", help="verify report invariants and return non-zero on failure")
    parser.add_argument("--print", dest="print_report", action="store_true", help="print rendered report summary")
    parser.add_argument("--output-dir", default="runs/latest/torture")
    args = parser.parse_args(argv)

    result = run_torture_suite(
        profile_name=args.profile,
        seed=int(args.seed),
        output_dir=args.output_dir,
        enable_qt=not bool(args.no_qt),
        require_qt=bool(args.require_qt),
    )
    if args.print_report:
        print(render_torture_report(result), end="")
    errors = check_torture_result(result)
    if args.check and (not result.ok or errors):
        for err in errors:
            print(f"[ERROR] torture-suite: {err}")
        return 1
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
