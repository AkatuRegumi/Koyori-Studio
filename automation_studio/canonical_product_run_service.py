from __future__ import annotations

from automation_studio.action_effect_verification import (
    canonical_result_verification,
    summarize_orchestrator_episodes,
)
from automation_studio.resident_run_journal import blueprint_document_sha256
from automation_studio.visual_aim import visual_aim_summary
from automation_studio.blueprint_v2.serializer import parse_blueprint_v2
from automation_studio.canonical_authoring_contract import atomic_compile_inputs

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import json
from pathlib import Path
import queue
import threading
import time
from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics
from typing import Any, Callable, Mapping

from automation_studio.blueprint_runtime_product import (
    BlueprintProductRun,
    CANONICAL_TERMINAL_CLEANUP_CONTRACT,
    CANONICAL_TERMINAL_CLEANUP_SCHEMA,
    CompiledBlueprintProduct,
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_compiled_blueprint_product,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.product_run_viewmodel import (
    LIFECYCLE_COMPILING,
    LIFECYCLE_FAILED,
    LIFECYCLE_MATERIALIZING,
    LIFECYCLE_READY,
    LIFECYCLE_RUNNING,
    LIFECYCLE_SUCCEEDED,
    LIFECYCLE_CANCELLED,
    PHASE_ACTIVE,
    PHASE_COMPLETED,
    PHASE_FAILED,
    PHASE_NOT_STARTED,
    PHASE_PENDING,
    PRODUCT_RUN_IDENTITY_SCHEMA,
    PROJECTION_DETAIL_DIAGNOSTIC,
    PROJECTION_DETAIL_ESSENTIAL,
    ProductRunViewModel,
    ProductRunViewProjector,
    ProductRunViewStore,
)
from automation_studio.bounded_cycle_gate import (
    BOUNDED_CYCLE_BUDGET_COMPLETION_DETAILS,
    BOUNDED_CYCLE_COUNT_COMPLETED,
    BOUNDED_CYCLE_DISPATCH_COMPLETED,
    BOUNDED_CYCLE_ELAPSED_COMPLETED,
    BOUNDED_CYCLE_GATE_OP,
)
from automation_studio.project_module_authoring import strip_project_module_authoring_metadata
from automation_studio.runtime_plan.run_control import RunControl, create_run_control
from automation_studio.run_health_summary import public_task_progress

CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA = "canonical_product_run_service_v0_1"
CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT = (
    "saved_blueprint_standard_compiler_unique_runner_single_product_run_identity_v0_1"
)
CANONICAL_PRODUCT_RUN_EVENT_SCHEMA = "canonical_product_run_event_v0_1"

PRODUCT_RUN_COMPLETED = "canonical_product_run_completed"
PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED = BOUNDED_CYCLE_ELAPSED_COMPLETED
PRODUCT_RUN_BOUNDED_CYCLE_COMPLETED = BOUNDED_CYCLE_COUNT_COMPLETED
PRODUCT_RUN_BOUNDED_DISPATCH_COMPLETED = BOUNDED_CYCLE_DISPATCH_COMPLETED
PRODUCT_RUN_STEP_BUDGET_EXCEEDED = "runner_step_budget_exceeded"
PRODUCT_RUN_CONTINUOUS_NO_WAIT_EXCEEDED = "continuous_no_wait_step_budget_exceeded"
PRODUCT_RUN_RUNNER_FAILED = "canonical_product_run_runner_failed"
PRODUCT_RUN_COMPILE_FAILED = "canonical_product_run_compile_failed"
PRODUCT_RUN_MATERIALIZATION_FAILED = "canonical_product_run_materialization_failed"
PRODUCT_RUN_EXECUTION_FAILED = "canonical_product_run_execution_failed"
CANONICAL_EVENT_PROJECTION_DETACHMENT_CONTRACT = (
    "canonical_runtime_events_external_async_diagnostics_product_essential_projection_v0_1"
)
CANONICAL_BOUNDED_AUDIT_TRACE_CONTRACT = (
    "essential_projection_bounded_product_run_audit_trace_independent_of_detailed_stream_v0_1"
)


def _compile_canonical_product_source(
    project_path: str | Path,
    *,
    registry: NodeRegistry | None = None,
) -> CompiledBlueprintProduct:
    """Single standard-compiler callsite owned by the canonical product service.

    Both normal product runs and read-only admission probes converge here so the
    canonical product layer owns one compiler callsite rather than duplicating
    standard-compiler authority across product-service entrypoints.
    """

    return compile_saved_blueprint_product(Path(project_path).resolve(), registry=registry)


def _clone_compiled_product(compiled: CompiledBlueprintProduct) -> CompiledBlueprintProduct:
    from automation_studio.nodes.builtin import default_registry

    return CompiledBlueprintProduct(
        source_path=compiled.source_path,
        project=deepcopy(compiled.project),
        plan=deepcopy(compiled.plan),
        registry=default_registry(),
    )


class _SessionAtomicSource:
    """One pinned SC4 file and its key child. Only the canonical probe fills the plan."""

    def __init__(self, files):
        self.files = tuple(files)
        self.compiled = None
        self._resources = None
        self._bounds = None
        self._identities = None
        self.root_sha256_hex = self.files[0][1].hex() if self.files else ""

    def matches_disk(self, path: Path) -> bool:
        resolved = Path(path).resolve()
        if not self.files or self.files[0][0] != resolved:
            return False
        try:
            return all(
                file_path.is_file() and hashlib.sha256(file_path.read_bytes()).digest() == expected
                for file_path, expected in self.files
            )
        except OSError:
            return False

    def verify_disk(self, path: Path) -> None:
        if not self.matches_disk(path):
            raise ValueError("CANONICAL_COMPILE_SOURCE_CHANGED")

    def resources(self, path, load, *, verified: bool = False):
        # Structural resources only. Never cache a policy decision, target or authorization.
        if not verified:
            self.verify_disk(path)
        if self._resources is None:
            self._resources = tuple(load())
        return self._resources

    def bounds(self, path, load, *, verified: bool = False):
        # Pure structural settings & default step count; never caches policy/authorization.
        if not verified:
            self.verify_disk(path)
        if self._bounds is None:
            self._bounds = load()
        return self._bounds

    def identities(self, path, compute, *, verified: bool = False):
        # Pure deterministic SHA-256 digests bound to self.files exact bytes.
        if not verified:
            self.verify_disk(path)
        if self._identities is None:
            self._identities = compute()
        return self._identities


class _AtomicCompileHandoff:
    """One reservation only. No services, input authorization or RunControl."""

    __slots__ = ("__pending", "_source", "_verified_path", "_consumed")

    def __init__(self, source=None):
        self.__pending = None
        self._consumed = False
        self._source = source
        self._verified_path: Path | None = None

    def _ensure_source_verified(self, path: Path) -> bool:
        source = self._source
        if source is None:
            return False
        resolved = Path(path).resolve()
        if self._verified_path == resolved:
            return True
        source.verify_disk(resolved)
        self._verified_path = resolved
        return True

    def resources(self, path, load):
        if self._ensure_source_verified(path):
            return self._source.resources(path, load, verified=True)
        return load()

    def bounds(self, path, load):
        if self._ensure_source_verified(path):
            return self._source.bounds(path, load, verified=True)
        return load()

    def root_sha256_hex(self, path: Path) -> str:
        if self._ensure_source_verified(path) and self._source.root_sha256_hex:
            return self._source.root_sha256_hex
        return hashlib.sha256(Path(path).resolve().read_bytes()).hexdigest()

    @staticmethod
    def fingerprint(path):
        # A single saved atom, optionally imported by one structural parent.
        # Restrict reuse to the complete set of compiler inputs known here.
        resolved = Path(path).resolve()
        root = resolved.read_bytes()
        project = parse_blueprint_v2(json.loads(root))
        return atomic_compile_inputs(project, resolved, root)

    def probe(self, path):
        from automation_studio.atomic_input_product import is_exact_atomic_keypress_compatible_plan

        resolved = Path(path).resolve()
        source = self._source
        if source is not None:
            self._ensure_source_verified(resolved)
            if source.compiled is not None:
                compiled = _clone_compiled_product(source.compiled)
                self.__pending = source.files, compiled
                return compiled, bool(is_exact_atomic_keypress_compatible_plan(compiled.plan))
            files = source.files
        else:
            files = self.fingerprint(resolved)
        compiled = _compile_canonical_product_source(resolved, registry=None)
        compatible = bool(is_exact_atomic_keypress_compatible_plan(compiled.plan))
        if files:
            if source is not None:
                source.verify_disk(resolved)
            elif files != self.fingerprint(resolved):
                raise ValueError("CANONICAL_COMPILE_SOURCE_CHANGED")
            if source is not None:
                source.compiled = _clone_compiled_product(compiled)
            self.__pending = files, compiled
        return compiled, compatible

    def take(self, path):
        if self._consumed:
            return None
        self._consumed = True
        resolved = Path(path).resolve()
        if self.__pending is None and self._source is not None and self._source.compiled is None:
            # Explicit supervised policies skip the short-key compatibility probe.
            self.probe(resolved)
        pending, self.__pending = self.__pending, None
        if pending is None:
            if self._source is not None:
                self._source.verify_disk(resolved)
                self._verified_path = resolved
                return _clone_compiled_product(self._source.compiled)
            return None
        files, compiled = pending
        if self._source is not None and files == self._source.files:
            # Always re-verify exact file bytes on disk immediately before execution.
            self._source.verify_disk(resolved)
            self._verified_path = resolved
        elif files != self.fingerprint(resolved):
            raise ValueError("CANONICAL_COMPILE_SOURCE_CHANGED")
        return compiled

    def identities(self, path: Path, compute):
        if self._source is not None and self._verified_path == Path(path).resolve():
            return self._source.identities(path, compute, verified=True)
        return compute()


def probe_exact_atomic_keypress_compatibility_product(
    project_path: str | Path,
    *,
    registry: NodeRegistry | None = None,
    _handoff: _AtomicCompileHandoff | None = None,
) -> tuple[bool, tuple[str, ...]]:
    """Compile through the canonical product boundary and classify atomic input.

    The application facade must not invoke the standard compiler directly.  This
    read-only probe keeps compilation authority inside the canonical product
    service while sharing the exact RuntimePlan predicate used by the run-scoped
    atomic authorization gate.  It never runs the plan and never creates input
    authority.
    """

    from automation_studio.atomic_input_product import (
        is_exact_atomic_keypress_compatible_plan,
    )

    source_path = Path(project_path).resolve()
    try:
        if _handoff is not None and registry is None:
            compiled, compatible = _handoff.probe(source_path)
        else:
            compiled = _compile_canonical_product_source(source_path, registry=registry)
            compatible = bool(is_exact_atomic_keypress_compatible_plan(compiled.plan))
    except Exception as exc:
        return False, (f"compile_probe_error:{type(exc).__name__}:{exc}",)

    physical_ops = {
        "key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text",
        "mouse_move", "mouse_move_relative", "mouse_click", "mouse_down", "mouse_up", "mouse_double_click",
        "mouse_press", "mouse_drag", "mouse_scroll", "click_target", "move_to_target",
        "click_target_adv", "double_click_target", "press_target", "drag_target", "scroll_target",
    }
    summary = tuple(
        f"{str(getattr(node, 'spec', '') or '')}:{str(getattr(node, 'op', '') or '')}"
        for node in list(getattr(compiled.plan, "nodes", []) or [])
        if bool(getattr(node, "enabled", True))
        and str(getattr(node, "op", "") or "") in physical_ops
    )
    return compatible, summary


@dataclass(frozen=True)
class CanonicalProductRunRequest:
    """Generic request for one canonical Saved Blueprint product run.

    The request supplies only run bounds and execution settings. It does not
    select a Runner, choose a Capture backend, choose a model, interpret node
    business, or construct a RuntimePlan.
    """

    project_path: str | Path
    max_steps: int = 100
    run_timeout_ms: int | None = None
    execution_settings: Mapping[str, Any] = field(default_factory=dict)
    self_check: bool = False
    skip_wait: bool = False
    requested_run_id: str = ""
    expected_source_sha256: str = ""
    expected_dependency_closure: dict | None = None
    resumed_from_run_id: str = ""


def preflight_canonical_product(
    request: CanonicalProductRunRequest,
    *,
    services: RuntimeServiceBundle | None = None,
    registry: NodeRegistry | None = None,
    window_target_status: Callable[[], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only compiler/context projection, never a reservation or admission.

    Missing services are deliberately NOT inferred from imports or an installed
    backend. Materialization, fresh evidence, model admission and dispatch gates
    still belong to the normal product run. No provider/model is started here.
    """
    from automation_studio.blueprint_runtime_product import runtime_service_host_capabilities
    from automation_studio.nodes.execution_context import (
        assess_node_execution_context, runtime_plan_execution_context_requirements,
    )
    from automation_studio.nodes.specs import (
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT, EXECUTION_CONTEXT_SELF_CHECK,
    )

    path = Path(request.project_path).resolve()
    report: dict[str, Any] = {
        "schema": "canonical_product_preflight_v0_1", "source_blueprint_path": str(path),
        "compile_ok": False, "runner_started": False, "input_dispatched": False,
        "runtime_authorized": False, "projection_only": True,
        "scope": "saved_source_compiler_and_current_host_context_before_materialization",
        "unchecked_runtime_gates": ["fresh_evidence", "runtime_model_admission",
            "window_instance_and_lease", "input_ownership", "dispatch_admission"],
    }
    try:
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        compiled = _compile_canonical_product_source(path, registry=registry)
        if hashlib.sha256(path.read_bytes()).hexdigest() != before:
            raise ValueError("CANONICAL_COMPILE_SOURCE_CHANGED")
        report["source_sha256"] = "sha256:" + before
    except Exception as exc:
        report.update(status="COMPILE_REJECTED", reason=f"{type(exc).__name__}:{exc}")
        return report

    plan = compiled.plan
    settings = dict(plan.settings or {})
    settings.update(dict(request.execution_settings or {}))
    if window_target_status is not None and settings.get("real_input") and not settings.get("dry_run"):
        from automation_studio.desktop_actuation_product import preview_desktop_input_target

        target = preview_desktop_input_target(
            plan, supervised=bool(settings.get("supervised_broad_desktop")),
            services=services or RuntimeServiceBundle(), window_target_status=window_target_status,
        )
        report.update(compile_ok=True, scope="saved_input_target_preview",
                      status="TARGET_PREVIEW", input_target_preview=target)
        return report
    context = EXECUTION_CONTEXT_SELF_CHECK if request.self_check else EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    available = runtime_service_host_capabilities(services or RuntimeServiceBundle())
    requirements = runtime_plan_execution_context_requirements(plan, compiled.registry, context)
    nodes = []
    for node in plan.nodes:
        if not node.enabled:
            continue
        assessment = assess_node_execution_context(compiled.registry.get(node.spec), context,
            available_host_capabilities=available).to_dict()
        assessment.update(node_id=node.id, op=node.op,
            resource_bindings=node.to_dict()["input_bindings"])
        nodes.append(assessment)
    missing = sorted(set(requirements.required_host_capabilities) - available)
    unsupported = [n["node_id"] for n in nodes if n["status"] == "unsupported"]
    unspecified = [n["node_id"] for n in nodes if n["admissible"] is None]
    real_input = bool(settings.get("real_input", False)) and not bool(settings.get("dry_run", True))
    dependency_checks: list[dict[str, Any]] = []
    # The same exact RM1 check used before model materialization is read-only:
    # it verifies saved binding/artifact/admission identities, never loads YOLO.
    from automation_studio.approved_model_runtime_product import (
        _single_model_binding_set, _require_exact_runtime_model_admissions,
    )
    try:
        binding_set = _single_model_binding_set(plan)
        if binding_set is not None:
            proofs = _require_exact_runtime_model_admissions(source_blueprint_path=path,
                bindings=binding_set[1])
            dependency_checks.append({"owner": "runtime_model_admission_product", "ok": True,
                "state": "EXACT_ADMISSION_PRESENT", "binding_count": len(proofs),
                "model_loaded": False, "admission_granted_by_query": False})
    except Exception as exc:
        dependency_checks.append({"owner": "runtime_model_admission_product", "ok": False,
            "reason": f"{type(exc).__name__}:{exc}", "model_loaded": False})
    if hashlib.sha256(path.read_bytes()).hexdigest() != before:
        report.update(status="COMPILE_REJECTED", reason="CANONICAL_COMPILE_SOURCE_CHANGED")
        return report
    rejected_dependency = any(c["ok"] is False for c in dependency_checks)
    report.update(
        compile_ok=True, execution_context=context, nodes=nodes,
        required_host_capabilities=list(requirements.required_host_capabilities),
        available_host_capabilities=sorted(available), missing_host_capabilities=missing,
        unsupported_nodes=unsupported, unspecified_nodes=unspecified,
        resources=[{"resource_id": r.id, "resource_type": r.resource_type}
                   for r in compiled.project.resources],
        human_authorization_required=real_input,
        dependency_checks=dependency_checks,
        execution_settings={**{k: settings.get(k) for k in ("dry_run", "real_input", "real_perception")},
                            "execution_scope": plan.settings.get("execution_scope", "WINDOW")},
        status=("DEPENDENCY_REJECTED" if rejected_dependency else "CONTEXT_REJECTED" if unsupported else "HOST_MATERIALIZATION_REQUIRED" if missing
                else "CONTEXT_UNKNOWN" if unspecified else "CONTEXT_READY"),
        reason=("RUNTIME_DEPENDENCY_NOT_READY" if rejected_dependency else "NODE_EXECUTION_CONTEXT_UNSUPPORTED" if unsupported else
                "NODE_EXECUTION_HOST_CAPABILITY_MISSING" if missing else
                "NODE_EXECUTION_CONTEXT_UNSPECIFIED" if unspecified else ""),
    )
    return report


@dataclass(frozen=True)
class CanonicalProductRunReceipt:
    schema: str
    contract: str
    run_id: str
    source_blueprint_path: str
    project_name: str
    entry_node: str
    ok: bool
    phase: str
    run_state: str
    terminal_reason: str
    error: str
    runner_started: bool
    runner_run_id: str
    identity_match: bool
    runtime_event_count: int
    product_event_count: int
    runner_event_count: int
    service_diagnostic_keys: tuple[str, ...]
    standard_compiler: bool
    unique_runner: bool
    second_runner: bool
    qt_required: bool
    result_provenance: Mapping[str, Any] = field(default_factory=dict)
    failure_provenance: Mapping[str, Any] = field(default_factory=dict)
    receipt_provenance: Mapping[str, Any] = field(default_factory=dict)
    runtime_model_admissions: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    run_started_monotonic: float = 0.0
    source_blueprint_sha256: str = ""
    terminal_control: Mapping[str, Any] = field(default_factory=dict)
    terminal_cleanup_receipt: Mapping[str, Any] = field(default_factory=dict)
    key_delivery: Mapping[str, Any] = field(default_factory=dict)
    semantic_verification: Mapping[str, Any] = field(default_factory=dict)
    episode_verification_summary: Mapping[str, Any] = field(default_factory=dict)
    execution_settings: Mapping[str, Any] = field(default_factory=dict)
    task_progress: Mapping[str, Any] = field(default_factory=dict)
    visual_aim: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = {
            "schema": self.schema,
            "contract": self.contract,
            "run_id": self.run_id,
            "source_blueprint_path": self.source_blueprint_path,
            "project_name": self.project_name,
            "entry_node": self.entry_node,
            "ok": self.ok,
            "phase": self.phase,
            "run_state": self.run_state,
            "terminal_reason": self.terminal_reason,
            "error": self.error,
            "runner_started": self.runner_started,
            "run_started_monotonic": self.run_started_monotonic,
            "source_blueprint_sha256": self.source_blueprint_sha256,
            "terminal_control": dict(self.terminal_control),
            "terminal_cleanup_receipt": deepcopy(dict(self.terminal_cleanup_receipt)),
            "semantic_verification": deepcopy(dict(self.semantic_verification)),
            "episode_verification_summary": deepcopy(dict(self.episode_verification_summary)),
            "execution_settings": dict(self.execution_settings),
            "runner_run_id": self.runner_run_id,
            "identity_match": self.identity_match,
            "runtime_event_count": self.runtime_event_count,
            "product_event_count": self.product_event_count,
            "runner_event_count": self.runner_event_count,
            "service_diagnostic_keys": list(self.service_diagnostic_keys),
            "standard_compiler": self.standard_compiler,
            "unique_runner": self.unique_runner,
            "second_runner": self.second_runner,
            "qt_required": self.qt_required,
        }
        if self.key_delivery:
            data["key_delivery"] = deepcopy(self.key_delivery)
        if self.result_provenance:
            data["result_provenance"] = dict(self.result_provenance)
        if self.failure_provenance:
            data["failure_provenance"] = dict(self.failure_provenance)
        if self.receipt_provenance:
            data["receipt_provenance"] = dict(self.receipt_provenance)
        if self.runtime_model_admissions:
            data["runtime_model_admissions"] = [dict(item) for item in self.runtime_model_admissions]
        if self.task_progress:
            data["task_progress"] = deepcopy(dict(self.task_progress))
        if self.visual_aim:
            data["visual_aim"] = deepcopy(dict(self.visual_aim))
        return data


@dataclass(frozen=True)
class CanonicalProductRunOutcome:
    request: CanonicalProductRunRequest
    receipt: CanonicalProductRunReceipt
    product_run: BlueprintProductRun | None
    runtime_events: tuple[dict[str, Any], ...]
    run_control: RunControl
    view_model: ProductRunViewModel
    view_store: ProductRunViewStore

    @property
    def result(self) -> Any | None:
        return self.product_run.result if self.product_run is not None else None

    @property
    def service_diagnostics(self) -> dict[str, Any]:
        if self.product_run is None:
            return {}
        return dict(self.product_run.service_diagnostics or {})


def _exception_failure_provenance(exc: BaseException, *, phase: str) -> dict[str, Any]:
    code = str(getattr(exc, "code", "") or "").strip()
    detail = str(getattr(exc, "detail", "") or "").strip()
    payload: dict[str, Any] = {
        "origin": "canonical_product_run_service",
        "phase": str(phase or ""),
        "error_type": type(exc).__name__,
        "error_code": code or type(exc).__name__,
        "error_detail": detail or str(exc),
        "typed_error_code": bool(code),
    }
    diagnostic_context = getattr(exc, "diagnostics", None)
    if isinstance(diagnostic_context, Mapping) and diagnostic_context:
        # Exception-owned diagnostics are read-only provenance. They do not
        # participate in admission, service materialization or Runner behavior.
        payload["diagnostic_context"] = dict(diagnostic_context)
    return payload


RuntimeEventSink = Callable[[dict[str, Any]], None]
CompiledServiceMaterializer = Callable[
    [CompiledBlueprintProduct, RuntimeServiceBundle], RuntimeServiceBundle
]


class _BoundedCallbackObserver:
    """Best-effort callback adapter that never owns execution truth."""

    def __init__(self, callback: RuntimeEventSink | None, *, capacity: int = 64) -> None:
        self._callback = callback
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=max(1, int(capacity)))
        self._thread: threading.Thread | None = None
        self._closed = False
        self.dropped_count = 0
        if callback is not None:
            self._thread = threading.Thread(target=self._run, name="product-run-observer", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while True:
            payload = self._queue.get()
            try:
                if payload is None:
                    return
                try:
                    assert self._callback is not None
                    self._callback(dict(payload))
                except Exception:
                    pass
            finally:
                self._queue.task_done()

    def publish(self, payload: dict[str, Any]) -> None:
        if self._callback is None or self._closed:
            return
        item = dict(payload)
        try:
            self._queue.put_nowait(item)
            return
        except queue.Full:
            pass
        try:
            dropped = self._queue.get_nowait()
            self._queue.task_done()
            if dropped is not None:
                self.dropped_count += 1
        except queue.Empty:
            self.dropped_count += 1
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            self.dropped_count += 1

    def close(self, *, flush_timeout: float = 0.25) -> None:
        if self._callback is None or self._closed:
            return
        self._closed = True
        deadline = time.monotonic() + max(0.0, float(flush_timeout))
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.001)
        while True:
            try:
                pending = self._queue.get_nowait()
                self._queue.task_done()
                if pending is not None:
                    self.dropped_count += 1
            except queue.Empty:
                break
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread is not None:
            self._thread.join(timeout=0.02)


class _RunControlProjectionObserver:
    """Read-only RunControl event projection for live pause/stop visibility."""

    def __init__(self, control: RunControl, projector: ProductRunViewProjector) -> None:
        self._control = control
        self._projector = projector
        self._next_index = 0
        self._drain_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="run-control-projector", daemon=True)
        self._thread.start()

    def _drain(self) -> None:
        with self._drain_lock:
            events = self._control.events_since(self._next_index)
            for event in events:
                self._projector.record_control_event(event)
                self._next_index = int(event["sequence"]) + 1

    def drain(self) -> None:
        """Project all RunControl facts available at this exact boundary."""
        self._drain()

    def _run(self) -> None:
        while not self._stop.wait(0.05):
            self._drain()
            interaction_diagnostics.sample_if_due(self._control)
        self._drain()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=0.05)
        self._drain()


def _canonical_json_digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _compiled_identities(compiled: Any) -> tuple[str, str]:
    # Project/module authoring is an editing-domain fact. It must not change
    # the normalized product protocol identity or imply a RuntimePlan delta.
    blueprint_payload = strip_project_module_authoring_metadata(compiled.project.to_dict())
    plan_payload = dict(compiled.plan.to_dict())
    plan_meta = dict(plan_payload.get("meta", {}) or {})
    # Product identities must describe the compiled protocol, not the instant
    # at which an equivalent plan happened to be materialized.  Both fields
    # below are diagnostic provenance and are intentionally excluded from the
    # canonical plan digest.
    plan_meta.pop("source_blueprint_path", None)
    plan_meta.pop("compiled_at", None)
    plan_payload["meta"] = plan_meta
    return _canonical_json_digest(blueprint_payload), _canonical_json_digest(plan_payload)


def _result_summary(product_run: BlueprintProductRun | None) -> dict[str, Any]:
    if product_run is None:
        return {}
    result = product_run.result
    return {
        "run_id": str(result.run_id or ""),
        "ok": bool(result.ok),
        "run_state": str(result.run_state or ""),
        "error": str(result.error or ""),
        "run_started_at": str(result.run_started_at or ""),
        "run_finished_at": str(result.run_finished_at or ""),
        "run_elapsed_ms": int(result.run_elapsed_ms or 0),
        "visited_count": result.history_retention.get("visited", {}).get("total", len(result.visited)),
        "trace_count": result.history_retention.get("trace", {}).get("total", len(result.trace)),
        "control_event_count": result.run_control.get("event_count", len(result.control_events)),
        "controller_result_count": len(result.controller_task_results),
        "recognition_health": result.recognition_health,
        "goal_dispatch_result_count": len(result.goal_dispatch_results),
    }


def _task_progress(result, project, effect_state):
    progress = result.task_progress
    if not progress:
        return {}
    target, completed, verified = (progress[key] for key in ("target_rounds", "completed_rounds", "verified_rounds"))
    if result.run_state in {"cancelled", "stopped", "timeout"}:
        verdict = "interrupted"
    elif result.ok and verified == target and effect_state == "VERIFIED":
        verdict = "achieved"
    elif verified or 0 < completed < target or (not result.ok and progress["has_verified_stage"]):
        verdict = "partial"
    elif not result.ok or effect_state == "REJECTED":
        verdict = "failed"
    else:
        verdict = "executed_unverified"
    if verdict == "achieved" and progress.get("recovery_attempts"):
        progress = dict(progress, recovery_outcome="verified_after_recovery")
    labels = {node.id: node.title for node in project.nodes}
    labels.update({instance.instance_id: instance.semantic_role_metadata.get("display_name")
                   for instance in project.subblueprint_instances})
    return public_task_progress({
        **progress, "overall_verdict": verdict,
        "stages": [dict(stage, label=labels.get(stage["stage_id"]) or stage["stage_id"])
                   for stage in progress["stages"]],
    })


def _runtime_topology_result(product_run: BlueprintProductRun | None) -> dict[str, Any]:
    """Bounded immutable-ready runtime facts consumed only by U2 projection."""

    if product_run is None:
        return {}
    result = product_run.result
    return {
        "run_id": str(result.run_id or ""),
        "run_state": str(result.run_state or ""),
        "controller_task_results": {
            str(key): dict(value) for key, value in result.controller_task_results.items()
        },
        "goal_dispatch_results": {
            str(key): dict(value) for key, value in result.goal_dispatch_results.items()
        },
        "inflight_task": dict(result.inflight_task or {}),
        "detection_bus_v2": dict(result.detection_bus_v2 or {}),
        "detection_bus_v2_event_count": len(result.detection_bus_v2_events),
        "detection_event_count": len(result.detection_events),
    }


def _effective_timeout_ms(request: CanonicalProductRunRequest) -> int:
    if request.run_timeout_ms is None:
        return 0
    return max(0, int(request.run_timeout_ms or 0))


def create_canonical_product_run_control(request: CanonicalProductRunRequest) -> RunControl:
    return create_run_control(
        run_id=str(request.requested_run_id or ""),
        run_timeout_ms=_effective_timeout_ms(request),
    )


def _bounded_cycle_completion_reason(result: Any) -> str:
    for event in reversed(list(getattr(result, "trace", ()) or ())):
        if (
            str(getattr(event, "op", "") or "") == BOUNDED_CYCLE_GATE_OP
            and str(getattr(event, "outcome", "") or "") == "completed"
        ):
            detail = str(getattr(event, "detail", "") or "")
            if detail in BOUNDED_CYCLE_BUDGET_COMPLETION_DETAILS:
                return detail
    trace_omitted = int(((getattr(result, "history_retention", {}) or {}).get("trace") or {}).get("omitted", 0) or 0)
    if trace_omitted > 0:
        for key, value in reversed(list((getattr(result, "variable_store", {}) or {}).items())):
            if not str(key).startswith("__bounded_cycle_gate__:") or not isinstance(value, Mapping):
                continue
            if str(value.get("outcome", "") or "") == "completed":
                detail = str(value.get("detail", "") or "")
                if detail in BOUNDED_CYCLE_BUDGET_COMPLETION_DETAILS:
                    return detail
    return ""


def _terminal_reason_for_result(product_run: BlueprintProductRun) -> str:
    result = product_run.result
    if bool(result.ok) and str(result.run_state) == "completed":
        bounded_reason = _bounded_cycle_completion_reason(result)
        return bounded_reason or PRODUCT_RUN_COMPLETED
    state = str(result.run_state or "failed")
    if state in {"stopped", "cancelled", "timeout"}:
        return f"canonical_product_run_{state}"
    error = str(result.error or "")
    if error.startswith("max_steps exceeded:"):
        return PRODUCT_RUN_STEP_BUDGET_EXCEEDED
    if error.startswith("continuous steps without a cooperative wait exceeded:") or error.startswith(
        "continuous pending sequence branches exceeded:"
    ):
        return PRODUCT_RUN_CONTINUOUS_NO_WAIT_EXCEEDED
    return PRODUCT_RUN_RUNNER_FAILED


_BOUNDED_RUNNER_AUDIT_EVENTS = frozenset(
    {
        "run_started",
        "run_finished",
        "node_enter",
        "node_exit",
        "active_goal_transitioned",
        "active_goal_dispatch_started",
        "active_goal_dispatch_resolved",
        "controller_event",
        "controller_task_signal_accepted",
        "controller_task_signal_rejected",
        "controller_task_started",
        "controller_task_finished",
        "controller_task_supervision_paused",
        "controller_task_supervision_resumed",
        "controller_task_supervision_terminal_race_resolved",
        "controller_task_supervision_cancelled",
        "controller_task_supervision_violation",
        "inflight_task_started",
        "inflight_task_terminal_collected",
        "inflight_task_terminal_collected_at_shutdown",
        "inflight_task_cancellation_requested",
        "inflight_task_cancellation_accepted",
        "inflight_task_input_ownership_released",
        "inflight_task_emergency_release",
        "replacement_dispatch_barrier_opened",
        "replacement_dispatch_barrier_remains_closed",
        "default_handoff_requested",
        "default_handoff_release",
        "default_handoff_return",
        "global_watcher_handoff_candidate",
        "global_watcher_trigger",
        "state_transition",
        "capability_invocation_terminal",
        "subblueprint_call_push",
        "subblueprint_call_return",
        "subblueprint_call_unwind",
        "subblueprint_call_interrupt",
        "action_effect_verified",
        "output_dispatch_cancelled_before_issue",
        "explicit_terminal_failure",
    }
)
_BOUNDED_RUNNER_AUDIT_FAILURE_TOKENS = (
    "failed",
    "failure",
    "error",
    "rejected",
    "refused",
    "violation",
    "timeout",
    "hung",
)


def _is_bounded_runner_audit_event(event: str) -> bool:
    normalized = str(event or "").strip().lower()
    return (
        normalized in _BOUNDED_RUNNER_AUDIT_EVENTS
        or any(token in normalized for token in _BOUNDED_RUNNER_AUDIT_FAILURE_TOKENS)
    )


def run_canonical_product(
    request: CanonicalProductRunRequest,
    *,
    services: RuntimeServiceBundle | None = None,
    registry: NodeRegistry | None = None,
    run_control: RunControl | None = None,
    runtime_event_callback: RuntimeEventSink | None = None,
    view_store: ProductRunViewStore | None = None,
    event_retention: int = 64,
    compiled_service_materializer: CompiledServiceMaterializer | None = None,
    detailed_view_projection: bool = False,
    _handoff: _AtomicCompileHandoff | None = None,
) -> CanonicalProductRunOutcome:
    """Execute one product run through the existing standard product host.

    This service is a lifecycle and observability boundary, not a runtime. It
    creates no scheduler, owns no node semantics, and delegates execution to
    ``run_compiled_blueprint_product`` which delegates once to the unique
    ``runtime_plan/runner.py`` implementation.
    """

    control = run_control or create_canonical_product_run_control(request)
    source_path = Path(request.project_path).resolve()
    projector = ProductRunViewProjector(
        run_id=str(control.run_id or ""),
        source_blueprint_path=str(source_path),
        event_capacity=max(1, int(event_retention or 1)),
        store=view_store,
        projection_detail=(
            PROJECTION_DETAIL_DIAGNOSTIC
            if bool(detailed_view_projection)
            else PROJECTION_DETAIL_ESSENTIAL
        ),
    )
    observer = _BoundedCallbackObserver(
        runtime_event_callback,
        capacity=max(1, int(event_retention or 1)),
    )
    control_observer = _RunControlProjectionObserver(control, projector)
    events: deque[dict[str, Any]] = deque(maxlen=max(1, int(event_retention or 1)))
    runtime_event_total = 0
    product_event_count = 0
    runner_event_count = 0
    runner_audit_event_count = 0
    compiled = None
    product_run: BlueprintProductRun | None = None
    terminal_cleanup: dict[str, Any] = {}

    def publish(payload: dict[str, Any]) -> None:
        nonlocal runtime_event_total
        frozen_payload = dict(payload or {})
        runtime_event_total += 1
        events.append(frozen_payload)
        projector.record_runtime_event(frozen_payload)
        observer.publish(frozen_payload)

    def emit_product_event(event: str, *, phase: str, detail: str = "", state: str = "") -> None:
        nonlocal product_event_count
        product_event_count += 1
        publish(
            {
                "schema_version": CANONICAL_PRODUCT_RUN_EVENT_SCHEMA,
                "event_origin": "canonical_product_run_service",
                "event": str(event or ""),
                "phase": str(phase or ""),
                "node_id": "",
                "detail": str(detail or ""),
                "state": str(state or control.state or ""),
                "run_id": str(control.run_id or ""),
                "tick_index": int(getattr(control, "tick_index", 0) or 0),
            }
        )

    def forward_runner_event(payload: dict[str, Any]) -> None:
        nonlocal runner_event_count, runner_audit_event_count
        # A Runner callback is a natural causal boundary: project any
        # RunControl facts that happened before the Runner fact so even very
        # short runs preserve occurrence order without post-run reordering.
        control_observer.drain()
        runner_event_count += 1
        event = dict(payload or {})
        event.setdefault("event_origin", "unique_runtime_plan_runner")
        if _is_bounded_runner_audit_event(str(event.get("event", "") or "")):
            runner_audit_event_count += 1
        publish(event)

    def forward_runner_audit_event(payload: dict[str, Any]) -> None:
        nonlocal runner_audit_event_count
        # Essential projection keeps a bounded audit trace but does not publish
        # a detailed Runner event stream, Topology update, external observer
        # callback, or per-event ViewModel snapshot.
        control_observer.drain()
        runner_audit_event_count += 1
        event = dict(payload or {})
        event.setdefault("event_origin", "unique_runtime_plan_runner")
        projector.record_runtime_event(event)

    def forward_product_phase(payload: dict[str, Any]) -> None:
        event = str(payload.get("event", "") or "")
        detail = str(payload.get("detail", "") or "")
        if event == "product_materialization_started":
            projector.record_phase(
                event=event,
                phase="materialization",
                lifecycle_state=LIFECYCLE_MATERIALIZING,
                detail=detail,
                phase_status=PHASE_ACTIVE,
            )
        elif event == "product_materialization_completed":
            projector.record_phase(
                event=event,
                phase="materialization",
                lifecycle_state=LIFECYCLE_MATERIALIZING,
                detail=detail,
                phase_status=PHASE_COMPLETED,
            )
        elif event == "product_runner_ready":
            projector.record_phase(
                event=event,
                phase="runner",
                lifecycle_state=LIFECYCLE_READY,
                detail=detail,
                phase_status=PHASE_PENDING,
            )
        elif event == "product_materialization_failed":
            projector.record_phase(
                event=event,
                phase="materialization",
                lifecycle_state=LIFECYCLE_MATERIALIZING,
                detail=detail,
                phase_status=PHASE_FAILED,
            )
        elif event == "product_capture_materialized":
            capture_fact = payload.get("capture_backend_product")
            if isinstance(capture_fact, Mapping):
                projector.record_capture_materialized(capture_fact)

    control_observer.drain()
    emit_product_event(
        "product_run_requested",
        phase="requested",
        detail=str(source_path),
        state="created",
    )
    projector.record_phase(
        event="product_compile_started",
        phase="compile",
        lifecycle_state=LIFECYCLE_COMPILING,
        detail=str(source_path),
        phase_status=PHASE_ACTIVE,
    )

    try:
        source_sha256 = "sha256:" + hashlib.sha256(source_path.read_bytes()).hexdigest()
        if request.expected_source_sha256 and source_sha256 != request.expected_source_sha256:
            raise ValueError("CANONICAL_COMPILE_SOURCE_HASH_MISMATCH")
        resume = None
        if request.resumed_from_run_id:
            from automation_studio.run_reports import read_resume_plan
            resume = read_resume_plan(request.resumed_from_run_id)
            if (resume["path"] != source_path.resolve() or not request.execution_settings.get("real_input")
                    or request.execution_settings.get("dry_run") or control.run_id == resume["run_id"]):
                raise ValueError("RESUME_FRESH_RUN_REQUIRED")
        compiled_from_handoff = False
        compiled = (_handoff.take(source_path)
                    if type(_handoff) is _AtomicCompileHandoff and registry is None else None)
        if compiled is not None:
            compiled_from_handoff = True
        else:
            compiled = _compile_canonical_product_source(source_path, registry=registry)
        def _compute_compiled_digests():
            bp_id, pl_id = _compiled_identities(compiled)
            return blueprint_document_sha256(compiled.project), bp_id, pl_id

        document_sha256, blueprint_identity, plan_identity = (
            _handoff.identities(source_path, _compute_compiled_digests)
            if compiled_from_handoff and type(_handoff) is _AtomicCompileHandoff
            else _compute_compiled_digests()
        )
        if "sha256:" + hashlib.sha256(source_path.read_bytes()).hexdigest() != source_sha256:
            raise ValueError("CANONICAL_COMPILE_SOURCE_CHANGED")
        from automation_studio.learned_capability_dependency_closure import (
            build_learned_capability_dependency_closure, dependency_closure_sha256, verify_materialized_dependency_closure,
        )
        from automation_studio.runtime_plan.task_progress import capability_sequence
        locked = resume["closure"] if resume else request.expected_dependency_closure
        if locked:
            verify_materialized_dependency_closure(source_path, locked)
        round_gate, round_closure = "", None
        if request.execution_settings.get("real_input") and not request.self_check:
            _, round_gate, rounds = capability_sequence(compiled.plan, compiled.plan.node_map())
            if resume and (not round_gate or rounds != resume["remaining"] + resume["offset"]):
                raise ValueError("RESUME_ROUND_GATE_MISMATCH")
            if round_gate:
                round_closure = locked or build_learned_capability_dependency_closure(source_path)
                if round_closure["root_blueprint_sha256"] != source_sha256:
                    raise ValueError("CANONICAL_COMPILE_SOURCE_CHANGED")
    except Exception as exc:
        if not bool(control.snapshot().get("terminal", False)):
            control.finish("failed", f"compile_failed:{type(exc).__name__}:{exc}")
        emit_product_event(
            "product_run_failed",
            phase="compile",
            detail=f"{type(exc).__name__}: {exc}",
            state="failed",
        )
        projector.record_phase(
            event="product_compile_failed",
            phase="compile",
            lifecycle_state=LIFECYCLE_COMPILING,
            detail=f"{type(exc).__name__}: {exc}",
            phase_status=PHASE_FAILED,
        )
        receipt = CanonicalProductRunReceipt(
            schema=CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA,
            contract=CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT,
            run_id=str(control.run_id or ""),
            source_blueprint_path=str(source_path),
            project_name="",
            entry_node="",
            ok=False,
            phase="compile",
            run_state="failed",
            terminal_reason=PRODUCT_RUN_COMPILE_FAILED,
            error=f"{type(exc).__name__}: {exc}",
            runner_started=False,
            runner_run_id="",
            identity_match=False,
            runtime_event_count=runtime_event_total,
            product_event_count=product_event_count,
            runner_event_count=runner_event_count,
            service_diagnostic_keys=(),
            standard_compiler=False,
            unique_runner=True,
            second_runner=False,
            qt_required=False,
            failure_provenance=_exception_failure_provenance(exc, phase="compile"),
        )
        control_observer.close()
        projector.record_terminal(
            lifecycle_state=LIFECYCLE_FAILED,
            terminal_reason=PRODUCT_RUN_COMPILE_FAILED,
            receipt_summary=receipt.to_dict(),
            runner_status=PHASE_NOT_STARTED,
        )
        observer.close()
        return CanonicalProductRunOutcome(
            request=request,
            receipt=receipt,
            product_run=None,
            runtime_events=tuple(events),
            run_control=control,
            view_model=projector.snapshot(),
            view_store=projector.store,
        )

    effective_settings = {**dict(compiled.plan.settings or {}), **dict(request.execution_settings or {})}
    execution_qualification = {key: bool(effective_settings.get(key, default)) for key, default in (
        ("dry_run", True), ("real_input", False), ("real_perception", False), ("approved_target_preparation", False))}
    execution_qualification["self_check"] = bool(request.self_check)
    execution_qualification["execution_scope"] = compiled.plan.settings.get("execution_scope", "WINDOW")
    if round_closure:
        execution_qualification["resume_dependency_sha256"] = dependency_closure_sha256(round_closure)
    if resume:
        execution_qualification.update(resumed_from_run_id=resume["run_id"], verified_round_offset=resume["offset"])
    projector.set_compiled_identity(
        source_blueprint_sha256=source_sha256,
        blueprint_identity=blueprint_identity,
        plan_identity=plan_identity,
        project_name=str(compiled.plan.project_name or ""),
        entry_node=str(compiled.plan.entry_node or ""),
    )
    projector.record_phase(
        event="product_compile_completed",
        phase="compile",
        lifecycle_state=LIFECYCLE_COMPILING,
        detail=str(compiled.plan.meta.get("product_path", "")),
        phase_status=PHASE_COMPLETED,
    )
    emit_product_event(
        "product_run_compiled",
        phase="compiled",
        detail=str(compiled.plan.meta.get("product_path", "")),
        state="created",
    )

    replay_closure = None
    reviewed_desktop_replay = any(export.enabled and export.metadata.get("computer_use_review_goal")
                                  for export in compiled.project.project_capability_exports)
    product_runtime_entered = False
    try:
        if reviewed_desktop_replay and execution_qualification["real_input"] and not request.self_check:
            from automation_studio.learned_capability_dependency_closure import build_learned_capability_dependency_closure

            replay_closure = build_learned_capability_dependency_closure(compiled.source_path)
            if replay_closure["root_blueprint_sha256"] != source_sha256:
                raise ValueError("CANONICAL_REVIEW_EXPORT_SOURCE_CHANGED")
        effective_services = services or RuntimeServiceBundle()
        if compiled_service_materializer is not None:
            effective_services = compiled_service_materializer(compiled, effective_services)
            if not isinstance(effective_services, RuntimeServiceBundle):
                raise TypeError(
                    "compiled service materializer must return RuntimeServiceBundle"
                )
        cleanup_observer = effective_services.terminal_cleanup_observer
        def observe_cleanup(receipt: dict[str, Any]) -> None:
            terminal_cleanup.update(deepcopy(receipt))
            if cleanup_observer is not None:
                cleanup_observer(deepcopy(receipt))
        effective_services = replace(effective_services, terminal_cleanup_observer=observe_cleanup)
        if effective_services.execution_evidence_sink is not None:
            effective_services.execution_evidence_sink({
                "event": "run_compiled", "run_id": control.run_id,
                "source_blueprint_sha256": source_sha256,
                "blueprint_document_sha256": document_sha256,
                "blueprint_identity": blueprint_identity,
                "steps": [{"node_id": node.id, "op": node.op} for node in compiled.plan.nodes],
            })
        product_runtime_entered = True
        product_run = run_compiled_blueprint_product(
            compiled,
            resumed_round_gate=round_gate if resume else "",
            verified_round_offset=resume["offset"] if resume else 0,
            services=effective_services,
            max_steps=max(1, int(request.max_steps or 1)),
            run_timeout_ms=request.run_timeout_ms,
            run_control=control,
            runtime_event_callback=(
                forward_runner_event
                if runtime_event_callback is not None or bool(detailed_view_projection)
                else None
            ),
            runtime_audit_event_callback=(
                None
                if runtime_event_callback is not None or bool(detailed_view_projection)
                else forward_runner_audit_event
            ),
            runtime_audit_event_filter=(
                None
                if runtime_event_callback is not None or bool(detailed_view_projection)
                else _is_bounded_runner_audit_event
            ),
            product_phase_callback=forward_product_phase,
            execution_settings=dict(request.execution_settings or {}),
            self_check=bool(request.self_check),
            skip_wait=bool(request.skip_wait),
        )
    except Exception as exc:
        interruption = control.hold_interruption()
        ownership = services.physical_hid_input_ownership if services is not None else None
        zero_down_interruption = (not product_runtime_entered and interruption in {"cancelled", "stopped"}
                                  and ownership is not None and ownership.clean)
        if zero_down_interruption:
            # The only runtime that can issue input was never entered.
            terminal_cleanup = {
                "schema": CANONICAL_TERMINAL_CLEANUP_SCHEMA,
                "contract": CANONICAL_TERMINAL_CLEANUP_CONTRACT,
                "run_id": control.run_id,
                "cleanup_complete": True,
                "terminal_input_release_confirmed": True,
                "physical_down_events_issued": 0,
                "participant_count": 0,
                "present_participant_count": 0,
                "failed_participants": [],
                "items": [],
                "unique_runner": True,
                "second_runner": False,
            }
            if services.terminal_cleanup_observer is not None:
                services.terminal_cleanup_observer(deepcopy(terminal_cleanup))
        if not bool(control.snapshot().get("terminal", False)):
            control.finish(interruption if zero_down_interruption else "failed",
                           f"product_execution_failed:{type(exc).__name__}:{exc}")
        interrupted_before_runtime = control.state in {"cancelled", "stopped"} and not product_runtime_entered
        emit_product_event(
            "product_run_finished" if interrupted_before_runtime else "product_run_failed",
            phase="product_execution",
            detail=f"{type(exc).__name__}: {exc}",
            state=str(control.state or "failed"),
        )
        runner_started = bool(control.started_at) or any(
            item.get("event_origin") == "unique_runtime_plan_runner"
            and item.get("event") == "run_started"
            for item in events
        )
        failure_phase = "product_execution" if runner_started else "materialization"
        terminal_reason = (
            f"canonical_product_run_{control.state}" if interrupted_before_runtime else
            PRODUCT_RUN_EXECUTION_FAILED if runner_started else PRODUCT_RUN_MATERIALIZATION_FAILED
        )
        receipt = CanonicalProductRunReceipt(
            schema=CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA,
            contract=CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT,
            run_id=str(control.run_id or ""),
            source_blueprint_path=str(source_path),
            project_name=str(compiled.plan.project_name or ""),
            entry_node=str(compiled.plan.entry_node or ""),
            ok=False,
            phase=failure_phase,
            run_state=str(control.state or "failed"),
            terminal_reason=terminal_reason,
            error=f"{type(exc).__name__}: {exc}",
            runner_started=runner_started,
            run_started_monotonic=float(control.snapshot().get("started_monotonic", 0.0)),
            source_blueprint_sha256=source_sha256,
            terminal_control=control.terminal_control(),
            terminal_cleanup_receipt=deepcopy(terminal_cleanup),
            execution_settings=execution_qualification,
            runner_run_id=(str(control.run_id or "") if runner_started else ""),
            identity_match=runner_started,
            runtime_event_count=runtime_event_total,
            product_event_count=product_event_count,
            runner_event_count=runner_event_count,
            service_diagnostic_keys=(),
            standard_compiler=(compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"),
            unique_runner=True,
            second_runner=False,
            qt_required=bool(compiled.plan.meta.get("qt_required", False)),
            failure_provenance=_exception_failure_provenance(exc, phase=failure_phase),
        )
        control_observer.close()
        projector.record_terminal(
            lifecycle_state=LIFECYCLE_CANCELLED if interrupted_before_runtime else LIFECYCLE_FAILED,
            terminal_reason=terminal_reason,
            receipt_summary=receipt.to_dict(),
            runner_status=(PHASE_FAILED if runner_started else PHASE_NOT_STARTED),
        )
        observer.close()
        return CanonicalProductRunOutcome(
            request=request,
            receipt=receipt,
            product_run=None,
            runtime_events=tuple(events),
            run_control=control,
            view_model=projector.snapshot(),
            view_store=projector.store,
        )

    result = product_run.result
    terminal_reason = _terminal_reason_for_result(product_run)
    # The unique Runner has already reached its terminal state. Drain and
    # close the read-only control observer before publishing the enclosing
    # product terminal fact so the trace remains causally ordered.
    control_observer.close()
    emit_product_event(
        "product_run_finished",
        phase="finished",
        detail=terminal_reason,
        state=str(result.run_state or control.state or ""),
    )
    # Explicit external diagnostics are asynchronous and non-authoritative.
    # Close the bounded observer before freezing terminal diagnostics so its
    # final dropped-count is accurate.  The default product path has no thread.
    observer.close()
    product_run.service_diagnostics["canonical_event_projection_telemetry"] = {
        "schema_version": "canonical_event_projection_detachment_state_v0_1",
        "contract": CANONICAL_EVENT_PROJECTION_DETACHMENT_CONTRACT,
        "behavior_authority": False,
        "diagnostics_only": True,
        "product_semantics_unchanged": True,
        "detail_level": projector.projection_detail,
        "internal_stage_telemetry_enabled": False,
        "internal_raw_record_count": 0,
        "internal_percentile_updates": 0,
        "hot_path_diagnostic_deepcopy_count": 0,
        "hot_path_detailed_trace_snapshot_count": (
            int(runtime_event_total) if projector.detailed_projection_enabled else 0
        ),
        "hot_path_detailed_topology_snapshot_count": (
            int(runtime_event_total) if projector.detailed_projection_enabled else 0
        ),
        "external_runtime_event_observer_registered": runtime_event_callback is not None,
        "external_runtime_event_observer_dropped_count": int(observer.dropped_count),
        "runtime_event_count": int(runtime_event_total),
        "product_event_count": int(product_event_count),
        "runner_event_count": int(runner_event_count),
        "runner_audit_event_count": int(runner_audit_event_count),
        "bounded_audit_trace_contract": CANONICAL_BOUNDED_AUDIT_TRACE_CONTRACT,
        "bounded_audit_trace_enabled": True,
        "bounded_audit_trace_detailed_stream_required": False,
    }
    identity = dict(product_run.product_run_identity or {})
    runner_run_id = str(result.run_id or "")
    identity_match = (
        bool(identity.get("identity_match", False))
        and runner_run_id == str(control.run_id or "")
    )
    approved_model_runtime = dict(product_run.service_diagnostics.get("approved_model_runtime", {}) or {})
    runtime_model_admissions = tuple(
        dict(item)
        for item in list(approved_model_runtime.get("runtime_admissions", []) or [])
        if isinstance(item, Mapping)
    )
    verification = canonical_result_verification(result, run_id=str(control.run_id or ""), project=compiled.project)
    if reviewed_desktop_replay:
        execution_qualification["recognition_dependency_closure_sha256"] = ""
        if replay_closure is not None:
            from automation_studio.learned_capability_dependency_closure import (
                LearnedCapabilityDependencyClosureError, dependency_closure_sha256, verify_materialized_dependency_closure,
            )

            try:
                verify_materialized_dependency_closure(compiled.source_path, replay_closure)
            except (OSError, LearnedCapabilityDependencyClosureError):
                pass  # Execution truth survives; a changed dependency cannot qualify this revision for review.
            else:
                execution_qualification["recognition_dependency_closure_sha256"] = dependency_closure_sha256(replay_closure)
    receipt = CanonicalProductRunReceipt(
        schema=CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA,
        contract=CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT,
        run_id=str(control.run_id or ""),
        source_blueprint_path=str(compiled.source_path),
        project_name=str(compiled.plan.project_name or ""),
        entry_node=str(compiled.plan.entry_node or ""),
        ok=bool(result.ok) and result.run_state == "completed" and identity_match,
        phase="finished",
        run_state=str(result.run_state or control.state or ""),
        terminal_reason=terminal_reason,
        error=str(result.error or ""),
        runner_started=True,
        runner_run_id=runner_run_id,
        identity_match=identity_match,
        runtime_event_count=runtime_event_total,
        product_event_count=product_event_count,
        runner_event_count=runner_event_count,
        service_diagnostic_keys=tuple(sorted(str(key) for key in product_run.service_diagnostics)),
        key_delivery=deepcopy(product_run.service_diagnostics.get("supervised_desktop_io", {}).get("last_hold_timing")
                              or product_run.service_diagnostics.get("atomic_input_product", {})
                              .get("last_input_result", {}).get("metadata", {}).get("targeted_win32_message", {})),
        standard_compiler=(compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"),
        unique_runner=True,
        second_runner=False,
        qt_required=bool(compiled.plan.meta.get("qt_required", False)),
        result_provenance=dict(getattr(result, "terminal_result_provenance", {}) or {}),
        failure_provenance=dict(getattr(result, "failure_provenance", {}) or {}),
        receipt_provenance=dict(getattr(result, "receipt_provenance", {}) or {}),
        runtime_model_admissions=runtime_model_admissions,
        run_started_monotonic=float(control.snapshot().get("started_monotonic", 0.0)),
        source_blueprint_sha256=source_sha256,
        terminal_control=control.terminal_control(),
        terminal_cleanup_receipt=deepcopy(dict(product_run.service_diagnostics.get("canonical_terminal_cleanup", {}) or {})),
        semantic_verification={"state": verification[0], "goal_id": verification[1],
            "reason": verification[2], "evidence_refs": list(verification[3]),
            "source": verification[4], "causal_verification": verification[5]},
        episode_verification_summary=summarize_orchestrator_episodes(result, run_id=str(control.run_id or "")),
        execution_settings=execution_qualification,
        task_progress=_task_progress(result, compiled.project, verification[0]),
        visual_aim=visual_aim_summary(result.data_outputs),
    )
    terminal_lifecycle = (
        LIFECYCLE_SUCCEEDED
        if bool(receipt.ok)
        else (
            LIFECYCLE_CANCELLED
            if str(receipt.run_state or "") in {"stopped", "cancelled"}
            else LIFECYCLE_FAILED
        )
    )
    projector.record_terminal(
        lifecycle_state=terminal_lifecycle,
        terminal_reason=terminal_reason,
        result_summary=_result_summary(product_run),
        receipt_summary=receipt.to_dict(),
        service_diagnostics=product_run.service_diagnostics,
        runtime_topology_result=_runtime_topology_result(product_run),
        runner_status=(PHASE_COMPLETED if bool(result.ok) else PHASE_FAILED),
    )
    return CanonicalProductRunOutcome(
        request=request,
        receipt=receipt,
        product_run=product_run,
        runtime_events=tuple(events),
        run_control=control,
        view_model=projector.snapshot(),
        view_store=projector.store,
    )


__all__ = [
    "CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA",
    "CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT",
    "CANONICAL_PRODUCT_RUN_EVENT_SCHEMA",
    "CANONICAL_EVENT_PROJECTION_DETACHMENT_CONTRACT",
    "PRODUCT_RUN_COMPLETED",
    "PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED",
    "PRODUCT_RUN_BOUNDED_CYCLE_COMPLETED",
    "PRODUCT_RUN_BOUNDED_DISPATCH_COMPLETED",
    "PRODUCT_RUN_STEP_BUDGET_EXCEEDED",
    "PRODUCT_RUN_CONTINUOUS_NO_WAIT_EXCEEDED",
    "PRODUCT_RUN_RUNNER_FAILED",
    "PRODUCT_RUN_COMPILE_FAILED",
    "PRODUCT_RUN_MATERIALIZATION_FAILED",
    "PRODUCT_RUN_EXECUTION_FAILED",
    "CanonicalProductRunRequest",
    "CanonicalProductRunReceipt",
    "CanonicalProductRunOutcome",
    "create_canonical_product_run_control",
    "run_canonical_product",
]
