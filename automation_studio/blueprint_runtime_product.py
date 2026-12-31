from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
import time
import warnings
from typing import Any, Callable, Mapping, Sequence

from automation_studio.blueprint_execution_budget import saved_run_timeout_ms
from automation_studio.runtime_plan.run_history import RUN_HISTORY_LIMIT
from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.capability_recovery import RECOVERY_PORT
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_SELF_CHECK,
)
from automation_studio.nodes.execution_context import (
    NodeExecutionContextAdmissionError,
    runtime_plan_execution_context_issues,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.models import RuntimePlan
from automation_studio.runtime_plan.runner import RuntimeRunResult, RuntimeTraceEvent, run_minimal_runtime_plan
from automation_studio.runtime_plan.run_control import RunControl, create_run_control


CANONICAL_TERMINAL_CLEANUP_SCHEMA = "canonical_terminal_cleanup_receipt_v0_1"
CANONICAL_TERMINAL_CLEANUP_CONTRACT = (
    "all_run_scoped_cleanup_participants_attempted_and_input_release_attested_v0_1"
)
CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY = "canonical_terminal_cleanup"
CANONICAL_TERMINAL_CLEANUP_INCOMPLETE = "CANONICAL_TERMINAL_CLEANUP_INCOMPLETE"
PRODUCT_PHASE_OBSERVATION_DIAGNOSTIC_KEY = "product_phase_observation"
PRODUCT_PHASE_OBSERVATION_FAILURE_CAPACITY = 8


@dataclass(frozen=True)
class RuntimeServiceBundle:
    """Host-provided services for one standard Blueprint product run.

    The bundle carries capabilities only. It does not select nodes, construct a
    RuntimePlan, interpret a game workflow, or create a second runtime.
    """

    controller_task_executor: Callable[..., Any] | None = None
    controller_task_real_input: bool = False
    controller_executor_catalog: dict[str, Callable[..., Any]] | None = None
    goal_dispatch_executor: Callable[..., Any] | None = None
    goal_dispatch_executor_real_input: bool = False
    scene_state_provider: Callable[..., Any] | None = None
    observation_barrier_awaiter: Callable[..., Any] | None = None
    desktop_operator_resolver: Callable[..., Any] | None = None
    desktop_target_admitter: Callable[..., Any] | None = None
    desktop_target_consumer: Callable[..., Any] | None = None
    desktop_target_lifecycle: Any | None = None
    desktop_operator_recovery_resolver: Callable[..., Any] | None = None
    desktop_recovery_confirmer: Callable[..., Any] | None = None
    strategy_selector: Callable[..., Any] | None = None
    strategy_utility_projector: Callable[..., Any] | None = None
    strategy_episode_committer: Callable[..., Any] | None = None
    strategy_candidate_episode_committer: Callable[..., Any] | None = None
    strategy_episode_checkpoint_committer: Callable[..., Any] | None = None
    strategy_commit_confirmer: Callable[..., Any] | None = None
    strategy_terminal_finalizer: Callable[..., Any] | None = None
    natural_language_goal_adapter: Callable[..., Any] | None = None
    constrained_goal_model_provider: Callable[[dict[str, Any]], Any] | None = None
    inflight_task_emergency_release: Callable[..., Any] | None = None
    controlled_workspace_executor: Callable[..., Any] | None = None
    telemetry_clock_ns: Callable[[], int] | None = None
    perception_diagnostics_observer: Callable[[dict[str, Any]], Any] | None = None
    observer_activation_context_provider: Callable[[], Any] | None = None
    live_control_diagnostics_observer: Callable[[dict[str, Any]], Any] | None = None
    input_executor: Callable[..., Any] | None = None
    action_pool_chooser: Callable[..., Any] | None = field(default=None, kw_only=True)
    # Application-owned simulation intent, never a materialized host capability.
    dry_run_input_requested: bool = field(
        default=False, kw_only=True, metadata={"materialization_request": True},
    )
    probe_executor: Callable[..., Any] | None = None
    watcher_probe_executor: Callable[..., Any] | None = None
    # Canonical OCR live-product host capability. The executor is what the
    # Runner consumes; registry/capture provider are optional composition
    # dependencies used only by the product materializer.
    ocr_executor: Callable[..., Any] | None = None
    ocr_backend_registry: Any | None = None
    ocr_capture_provider: Any | None = None
    capture_window_service: Any | None = None
    windows_capture_module: Any | None = None
    mss_capture_provider: Any | None = None
    capture_provider_registry: Any | None = None
    window_target_lease_provider: Callable[[str], Any] | None = None
    window_target_lease_validator: Callable[[Any], Any] | None = None
    input_service: Any | None = None
    external_integration_host: Any | None = None
    input_sleep_fn: Callable[[float], None] | None = None
    replay_monotonic_fn: Callable[[], float] | None = None
    desktop_handoff_window_check: Callable[[Any], str] | None = None
    input_window_service: Any | None = None
    external_input_authorization: Any | None = None
    atomic_input_authorization: Any | None = None
    supervised_desktop_authorization: Any | None = None
    supervised_desktop_emergency_stop_requested: Callable[[], bool] | None = None
    supervised_desktop_human_takeover_requested: Callable[[], bool] | None = None
    physical_hid_input_ownership: Any | None = None
    input_now_ms: Callable[[], int] | None = None
    terminal_cleanup_observer: Callable[[dict[str, Any]], Any] | None = None
    terminal_release_retry_observer: Callable[[Callable[[], dict[str, Any]]], None] | None = field(
        default=None, kw_only=True,
    )
    # Synchronous durable evidence boundary. Failure stops this run through the
    # existing product exception/cleanup path, unlike best-effort UI observers.
    execution_evidence_sink: Callable[[dict[str, Any]], None] | None = None
    # Product-owned, pre-actuation service materialization hook. It may only
    # derive run-scoped services/authorizations from the already-compiled Saved
    # Blueprint and current canonical run identity; it does not mutate the plan,
    # select nodes or execute input.
    compiled_actuation_service_materializer: Callable[..., Any] | None = None
    # Product-owned read-only committed SceneState projection observer. It is
    # presentation metadata only and has no provider/Runner/input authority.
    scene_state_projection_observer: Callable[[Mapping[str, Any]], Any] | None = field(
        default=None,
        kw_only=True,
    )
    actuation_snapshot_observer: Callable[[Callable[[], Mapping[str, Any]]], Any] | None = field(
        default=None, kw_only=True,
    )
    # Product-owned bounded latest-frame data-plane publisher. It receives an
    # already-published immutable FrameSnapshot and may only return opaque
    # payload transport metadata; it does not capture, schedule or execute.
    capture_frame_data_plane_publisher: Callable[[Any], Mapping[str, Any]] | None = field(
        default=None,
        kw_only=True,
    )
    yolo_executor: Callable[..., Any] | None = field(default=None, kw_only=True)
    yolo_backend_registry: Any | None = field(default=None, kw_only=True)
    yolo_capture_provider: Any | None = field(default=None, kw_only=True)
    # Read-only capture event observer for product-owned visual/diagnostic projections.
    # Keep this as the final field to preserve the sealed A0.2 service-bundle contract.
    capture_diagnostics_observer: Callable[[dict[str, Any]], Any] | None = None


def runtime_service_host_capabilities(
    services: RuntimeServiceBundle,
) -> frozenset[str]:
    """Project materialized service presence into generic host-capability names.

    Capability names are the RuntimeServiceBundle field names. This is a
    read-only projection: it does not select, build or invoke a service.
    """

    available: set[str] = set()
    for descriptor in fields(RuntimeServiceBundle):
        if descriptor.metadata.get("materialization_request", False):
            continue
        name = str(descriptor.name)
        value = getattr(services, name)
        if value is None:
            continue
        if isinstance(value, bool):
            if value:
                available.add(name)
            continue
        if isinstance(value, (str, bytes, tuple, list, dict, set, frozenset)):
            if value:
                available.add(name)
            continue
        available.add(name)
    return frozenset(available)


@dataclass(frozen=True)
class CompiledBlueprintProduct:
    source_path: Path
    project: BlueprintV2Project
    plan: RuntimePlan
    registry: NodeRegistry | None = None


@dataclass(frozen=True)
class BlueprintProductRun:
    compiled: CompiledBlueprintProduct
    result: RuntimeRunResult
    service_diagnostics: dict[str, Any] = field(default_factory=dict)
    product_run_identity: dict[str, Any] = field(default_factory=dict)


def compile_saved_blueprint_product(
    project_path: str | Path,
    *,
    registry: NodeRegistry | None = None,
    observation_layer_paths: Sequence[str | Path] | None = None,
) -> CompiledBlueprintProduct:
    source_path = Path(project_path).resolve()
    project = load_blueprint_v2(source_path)
    layer_composition: dict[str, Any] = {}
    if observation_layer_paths:
        from automation_studio.observation_layer_composition import (
            compose_observation_authoring_layers,
        )

        project, layer_composition = compose_observation_authoring_layers(
            project,
            source_blueprint_path=source_path,
            layer_paths=tuple(observation_layer_paths),
        )

    return compile_blueprint_product(project, source_path=source_path, registry=registry,
                                     layer_composition=layer_composition)


def compile_blueprint_product(
    project: BlueprintV2Project,
    *,
    source_path: str | Path,
    registry: NodeRegistry | None = None,
    layer_composition: dict[str, Any] | None = None,
) -> CompiledBlueprintProduct:
    """Compile parsed Blueprint v2 for static authoring review at its intended path."""
    source_path = Path(source_path).resolve()
    effective_registry = registry or default_registry()
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        effective_registry,
        source_path=source_path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_COMPILE,
    )
    plan.meta = dict(plan.meta or {})
    plan.meta.update(
        {
            "product_path": "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
            "source_blueprint_path": str(source_path),
            "runtime_plan_handbuilt": False,
            "qt_required": False,
        }
    )
    if layer_composition:
        plan.meta["observation_layer_composition"] = deepcopy(layer_composition)
    return CompiledBlueprintProduct(
        source_path=source_path,
        project=project,
        plan=plan,
        registry=effective_registry,
    )


def _effective_run_timeout_ms(plan: RuntimePlan, explicit_timeout_ms: int | None) -> int:
    if explicit_timeout_ms is not None:
        return max(0, int(explicit_timeout_ms or 0))
    return saved_run_timeout_ms(plan.settings)


AUTHORED_FIXTURE_DECISION_CLOCK_FORBIDDEN = "AUTHORED_FIXTURE_DECISION_CLOCK_FORBIDDEN"


def _reject_authored_fixture_decision_clocks(plan: RuntimePlan) -> None:
    """Fail closed when a live/canonical product plan carries fixture-only time.

    Positive now_ms values are a historical deterministic-fixture compatibility
    surface inside the generic Runner. They are not valid live product authority:
    canonical product execution must use the Runner-owned monotonic decision clock.
    Compilation/loading remains compatible so old Saved Blueprints can still be
    inspected and migrated deliberately instead of being silently reinterpreted.
    """

    offenders: list[str] = []
    for node in plan.nodes:
        try:
            configured = int(dict(getattr(node, "params", {}) or {}).get("now_ms", 0) or 0)
        except (TypeError, ValueError):
            continue
        if configured > 0:
            offenders.append(str(getattr(node, "id", "") or "<unknown>"))
    if offenders:
        raise ValueError(
            f"{AUTHORED_FIXTURE_DECISION_CLOCK_FORBIDDEN}: "
            "canonical product execution requires Runner-owned monotonic time; "
            "positive authored now_ms is fixture-only; "
            f"nodes={','.join(offenders)}"
        )


LIVE_TEMPLATE_PROBE_DIAGNOSTIC_KEY = "canonical_live_template_probe"
_LIVE_CLASSIC_PROBE_OPS = frozenset(
    {
        "template_match",
        "wait_template_match",
        "multi_template_match",
        "wait_multi_template_match",
        "color_match",
        "wait_color_match",
        "multi_color_match",
        "wait_multi_color_match",
    }
)


def _materialize_live_template_probe_executor(
    compiled: CompiledBlueprintProduct,
    services: RuntimeServiceBundle,
) -> tuple[RuntimeServiceBundle, dict[str, Any]]:
    """Attach the existing Qt-free template probe to real-perception products.

    Real perception must never interpret authored mock values as live evidence.
    The same product executor is used by approved real-input runs and by the
    read-only live-perception debug mode; only input admission differs. Classic
    template nodes that are not request-ready remain node-local fail-closed
    observations when reached. Other unsupported classic probe families fail
    closed instead of silently becoming mock observations.
    """

    if services.probe_executor is not None:
        return services, {
            "schema": "canonical_live_template_probe_materialization_v0_1",
            "materialized": False,
            "reason": "host_probe_executor_already_present",
            "mock_fallback": False,
        }

    plan = compiled.plan
    plan_settings = dict(getattr(plan, "settings", {}) or {})
    real_input_requested = bool(plan_settings.get("real_input", False))
    real_perception_requested = bool(plan_settings.get("real_perception", False))
    if not (real_input_requested or real_perception_requested):
        return services, {}

    probe_nodes = [
        node
        for node in list(getattr(plan, "nodes", []) or [])
        if bool(getattr(node, "enabled", True))
        and str(getattr(node, "op", "") or "") in _LIVE_CLASSIC_PROBE_OPS
    ]
    if not probe_nodes:
        return services, {}

    from automation_studio.runtime_plan.headless_template_runtime import (
        SUPPORTED_RUNTIME_TEMPLATE_OPS,
        build_gated_headless_template_probe_executor,
    )
    unsupported = [
        f"{getattr(node, 'id', '')}:{getattr(node, 'op', '')}"
        for node in probe_nodes
        if str(getattr(node, "op", "") or "") not in SUPPORTED_RUNTIME_TEMPLATE_OPS
    ]
    if unsupported:
        raise ValueError(
            "CANONICAL_LIVE_VISION_PROBE_UNSUPPORTED: "
            "live classic vision probes require a real product probe executor; "
            "mock fallback is forbidden; unsupported="
            + ",".join(unsupported)
        )

    from automation_studio.runtime_plan.headless_template_adapter import (
        analyze_headless_template_node_adapter,
    )
    project_root = Path(compiled.source_path).resolve().parent
    adapter = analyze_headless_template_node_adapter(
        plan,
        project_root=project_root,
        source_run_path="canonical_live_product",
    )
    blocked = [str(item) for item in adapter.get("blocked_nodes", []) or []]
    ready = [str(item) for item in adapter.get("request_ready_nodes", []) or []]
    candidates = [str(item) for item in adapter.get("candidate_nodes", []) or []]
    expected = [str(getattr(node, "id", "") or "") for node in probe_nodes]
    if set(candidates) != set(expected):
        raise ValueError(
            "CANONICAL_LIVE_TEMPLATE_ADAPTER_COVERAGE_MISMATCH: "
            f"candidates={candidates} expected={expected}"
        )

    from automation_studio.runtime_plan.headless_screen_capture import (
        ScreenMssHeadlessCaptureProvider,
    )
    capture_provider = services.mss_capture_provider or ScreenMssHeadlessCaptureProvider()
    if not bool(capture_provider.is_available()):
        raise ValueError(
            "CANONICAL_LIVE_TEMPLATE_CAPTURE_UNAVAILABLE: "
            f"screen_mss_headless unavailable: {capture_provider.import_error or 'unknown'}"
        )

    executor = build_gated_headless_template_probe_executor(
        plan,
        project_root=project_root,
        require_real_capture=True,
        allow_synthetic_fallback=False,
        capture_provider=capture_provider,
        routing_report={
            "canonical_live_product": True,
            "mock_fallback": False,
            "request_ready_nodes": ready,
            "blocked_nodes": blocked,
            "blocked_nodes_fail_closed_at_execution": True,
            "project_root": str(project_root),
        },
    )
    diagnostics = {
        "schema": "canonical_live_template_probe_materialization_v0_1",
        "materialized": True,
        "executor": type(executor).__name__,
        "provider_id": "screen_mss_headless",
        "request_ready_nodes": ready,
        "blocked_nodes": blocked,
        "blocked_nodes_fail_closed_at_execution": True,
        "mock_fallback": False,
        "real_capture_required": True,
        "real_input_requested": real_input_requested,
        "real_perception_requested": real_perception_requested,
        "runner_authority": False,
        "second_runner": False,
    }
    return replace(services, probe_executor=executor), diagnostics


def run_compiled_blueprint_product(
    compiled: CompiledBlueprintProduct,
    *,
    resumed_round_gate: str = "",
    verified_round_offset: int = 0,
    services: RuntimeServiceBundle | None = None,
    max_steps: int = 100,
    run_timeout_ms: int | None = None,
    run_control: RunControl | None = None,
    runtime_event_callback: Callable[[dict[str, Any]], None] | None = None,
    runtime_audit_event_callback: Callable[[dict[str, Any]], None] | None = None,
    runtime_audit_event_filter: Callable[[str], bool] | None = None,
    product_phase_callback: Callable[[dict[str, Any]], None] | None = None,
    execution_settings: dict[str, Any] | None = None,
    self_check: bool = False,
    skip_wait: bool = False,
) -> BlueprintProductRun:
    services = services or RuntimeServiceBundle()
    effective_compiled = compiled
    if execution_settings:
        plan = deepcopy(compiled.plan)
        plan.settings = dict(plan.settings or {})
        overrides = {key: value for key, value in execution_settings.items()
                     if key not in {"run_budget_mode", "execution_scope"}}
        plan.settings.update(overrides)
        plan.meta = dict(plan.meta or {})
        plan.meta["runtime_execution_settings_applied"] = sorted(str(key) for key in overrides)
        effective_compiled = CompiledBlueprintProduct(
            source_path=compiled.source_path,
            project=compiled.project,
            plan=plan,
            registry=compiled.registry,
        )

    _reject_authored_fixture_decision_clocks(effective_compiled.plan)
    replay_clock = services.replay_monotonic_fn
    if replay_clock is not None and (
        not services.dry_run_input_requested or effective_compiled.plan.settings.get("real_input") is True
    ):
        raise ValueError("REPLAY_CLOCK_REQUIRES_DRY_RUN")

    effective_timeout_ms = _effective_run_timeout_ms(effective_compiled.plan, run_timeout_ms)
    effective_run_control = run_control or create_run_control(run_timeout_ms=effective_timeout_ms)
    pending_terminal_events: list[tuple[Callable[..., Any], dict[str, Any]]] = []

    def terminal_fenced_callback(callback):
        if callback is None:
            return None
        def observe(event):
            if event.get("event") == "run_finished":
                pending_terminal_events.append((callback, dict(event)))
            else:
                callback(event)
        return observe
    if run_control is not None and not str(getattr(run_control, "run_id", "") or ""):
        raise ValueError("canonical product run requires a non-empty RunControl.run_id")
    if (
        run_control is not None
        and str(getattr(run_control, "state", "") or "") == "created"
        and run_timeout_ms is None
        and int(getattr(run_control, "run_timeout_ms", 0) or 0) == 0
        and effective_timeout_ms > 0
    ):
        # A caller-created control establishes identity before materialization.
        # When the caller did not override timeout, inherit the compiled plan's
        # generic timeout before the Runner starts.
        run_control.run_timeout_ms = effective_timeout_ms

    capture_runtime = None
    desktop_handoff = None
    model_runtime = None
    ocr_runtime = None
    yolo_runtime = None
    classic_vision_runtime = None
    actuation_runtime = None
    input_runtime = None
    atomic_input_runtime = None
    supervised_desktop_runtime = None
    controller_runtime = None
    effective_services = services
    result: RuntimeRunResult | None = None
    diagnostics: dict[str, Any] = {}
    runner_started = False

    execution_context = (
        EXECUTION_CONTEXT_SELF_CHECK
        if bool(self_check)
        else EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
    )
    execution_registry = effective_compiled.registry or default_registry()
    declared_requirements = runtime_plan_execution_context_requirements(
        effective_compiled.plan,
        execution_registry,
        execution_context,
    )
    diagnostics["node_execution_context_requirements"] = declared_requirements.to_dict()
    declared_context_issues = runtime_plan_execution_context_issues(
        effective_compiled.plan,
        execution_registry,
        execution_context,
        available_host_capabilities=None,
    )
    if declared_context_issues:
        raise NodeExecutionContextAdmissionError(declared_context_issues)

    if not bool(self_check):
        plan_settings = dict(getattr(effective_compiled.plan, "settings", {}) or {})
        real_obs_requested = bool(
            effective_services.probe_executor is not None
            or effective_services.scene_state_provider is not None
            or plan_settings.get("real_input")
            or plan_settings.get("real_perception")
            or plan_settings.get("dry_run") is False
        )
        if real_obs_requested:
            inline_mock_cases: list[str] = []
            for node in list(getattr(effective_compiled.plan, "nodes", []) or []):
                if not bool(getattr(node, "enabled", True)) or str(getattr(node, "op", "") or "") != "condition_group":
                    continue
                params = dict(getattr(node, "params", {}) or {})
                bindings = dict(getattr(node, "input_bindings", {}) or {})
                for idx in range(1, 6):
                    prefix = f"case_{idx}"
                    if not bool(params.get(f"{prefix}_enabled", False)) or bindings.get(f"{prefix}_bool"):
                        continue
                    kind = str(params.get(f"{prefix}_type", "bool") or "bool")
                    if kind in {"template_match", "color_match"}:
                        inline_mock_cases.append(f"{getattr(node, 'id', '')}.{prefix}:{kind}")
            if inline_mock_cases:
                raise ValueError(
                    "CONDITION_GROUP_INLINE_MOCK_FORBIDDEN_IN_REAL_OBSERVATION: "
                    "real/canonical observation requires bound formal probes or SceneState; "
                    f"inline_mock_cases={','.join(inline_mock_cases)}"
                )

    if (
        services.natural_language_goal_adapter is not None
        and services.constrained_goal_model_provider is not None
    ):
        raise ValueError(
            "canonical product host accepts one natural-language adapter authority; "
            "direct adapter and constrained model provider cannot coexist"
        )
    if services.constrained_goal_model_provider is not None:
        from automation_studio.natural_language_goal_adapter import (
            ConstrainedLLMNaturalLanguageGoalAdapter,
        )

        constrained_adapter = ConstrainedLLMNaturalLanguageGoalAdapter(
            services.constrained_goal_model_provider
        )
        effective_services = replace(
            services,
            natural_language_goal_adapter=constrained_adapter.adapt,
        )
        diagnostics["constrained_goal_model_provider"] = {
            "schema": "constrained_goal_model_provider_materialization_v0_1",
            "host_owned": True,
            "candidate_only": True,
            "schema_constrained_boundary": True,
            "direct_execution": False,
            "real_input": False,
            "shell_enabled": False,
            "strategy_memory_write": False,
            "blueprint_mutation": False,
            "second_runner": False,
        }

    def _finalize_strategy_memory_terminal(
        run_result: RuntimeRunResult,
    ) -> dict[str, Any] | None:
        finalizer = effective_services.strategy_terminal_finalizer
        if finalizer is None:
            return None
        had_strategy_commit_receipts = bool(run_result.strategy_memory_commit_receipts)
        from automation_studio.action_effect_verification import canonical_result_verification
        verification = canonical_result_verification(run_result, run_id=effective_run_control.run_id, project=effective_compiled.project)
        terminal_evidence = {
            "run_id": effective_run_control.run_id, "runner_run_id": run_result.run_id,
            "phase": "finished", "run_state": run_result.run_state,
            "runner_started": runner_started, "identity_match": run_result.run_id == effective_run_control.run_id,
            "standard_compiler": True, "unique_runner": True, "second_runner": False,
            "ok": run_result.ok, "error": run_result.error,
            "terminal_control": effective_run_control.snapshot(),
            "terminal_cleanup_receipt": deepcopy(diagnostics.get(CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY, {})),
            "semantic_verification": {"state": verification[0], "goal_id": verification[1],
                "causal_verification": verification[5]},
        }
        summary = finalizer(bool(run_result.ok), terminal_evidence=terminal_evidence,
            run_control=effective_run_control, canonical_result=run_result,
            canonical_project=effective_compiled.project)
        if not isinstance(summary, dict):
            raise TypeError("strategy terminal finalizer must return a dict")
        final_receipts = [dict(item) for item in summary.get("final_receipts", []) if isinstance(item, dict)]
        if (
            not had_strategy_commit_receipts
            and not final_receipts
            and summary.get("ok") is True
        ):
            return None
        by_episode = {str(item.get("episode_id", "")): item for item in final_receipts}
        if by_episode:
            run_result.strategy_memory_commit_receipts = [
                deepcopy(by_episode.get(str(item.get("episode_id", "")), item))
                for item in run_result.strategy_memory_commit_receipts
            ]
            for node_output in run_result.data_outputs.values():
                if not isinstance(node_output, dict):
                    continue
                receipt = node_output.get("commit_receipt")
                if isinstance(receipt, dict):
                    final = by_episode.get(str(receipt.get("episode_id", "")))
                    if final is not None:
                        node_output["commit_receipt"] = deepcopy(final)
                        if isinstance(node_output.get("result"), dict):
                            node_output["result"]["commit_receipt"] = deepcopy(final)
                confirmation = node_output.get("result")
                if isinstance(confirmation, dict) and confirmation.get("schema") == "strategy_memory_confirmation_v0_1":
                    final = by_episode.get(str(confirmation.get("episode_id", "")))
                    if final is not None and final.get("committed") is True:
                        confirmation["commit_id"] = str(final.get("commit_id", ""))
                        confirmation["committed_revision"] = int(final.get("committed_revision", 0) or 0)
                        confirmation["detail"] = "verified strategy memory commit confirmed at canonical run terminal"
                        node_output["commit_id"] = confirmation["commit_id"]
                        node_output["committed_revision"] = confirmation["committed_revision"]
            for confirmation in run_result.strategy_memory_confirmations:
                if not isinstance(confirmation, dict):
                    continue
                final = by_episode.get(str(confirmation.get("episode_id", "")))
                if final is not None and final.get("committed") is True:
                    confirmation["commit_id"] = str(final.get("commit_id", ""))
                    confirmation["committed_revision"] = int(final.get("committed_revision", 0) or 0)
                    confirmation["detail"] = "verified strategy memory commit confirmed at canonical run terminal"
        run_result.log_lines.append(
            f"[STRATEGY_TERMINAL_FINALIZE] ok={bool(summary.get('ok', False))} "
            f"aborted={bool(summary.get('aborted', False))} receipts={len(final_receipts)}"
        )
        if run_result.ok and not bool(summary.get("ok", False)):
            run_result.ok = False
            run_result.error = "STRATEGY_TERMINAL_COMMIT_FAILED"
            run_result.failure_provenance = {
                "origin": "canonical_product_host",
                "phase": "terminal_finalization",
                "service": "strategy_memory",
                "error_code": "STRATEGY_TERMINAL_COMMIT_FAILED",
                "node_id": "",
            }
            run_result.log_lines.append(
                "[PRODUCT_FINALIZER_FAILURE] phase=terminal_finalization "
                "service=strategy_memory error=STRATEGY_TERMINAL_COMMIT_FAILED"
            )
        return summary

    def emit_product_phase(
        event: str,
        *,
        detail: str = "",
        facts: Mapping[str, Any] | None = None,
    ) -> None:
        callback = product_phase_callback
        if callback is None:
            return
        try:
            payload = {
                "schema_version": "blueprint_product_host_phase_v0_1",
                "event_origin": "blueprint_product_host",
                "event": str(event or ""),
                "phase": "materialization",
                "detail": str(detail or ""),
                "state": str(effective_run_control.state or "created"),
                "run_id": str(effective_run_control.run_id or ""),
                "tick_index": int(getattr(effective_run_control, "tick_index", 0) or 0),
            }
            if isinstance(facts, Mapping):
                payload.update({str(key): value for key, value in facts.items()})
            callback(payload)
        except Exception as exc:
            # Phase observation is deliberately non-authoritative, but a failed
            # projection must never disappear silently.  Keep a bounded
            # diagnostic copy and emit a visible warning while preserving the
            # product run's execution/result authority.
            diagnostic = diagnostics.setdefault(
                PRODUCT_PHASE_OBSERVATION_DIAGNOSTIC_KEY,
                {
                    "schema_version": "product_phase_observation_diagnostic_v0_1",
                    "behavior_authority": False,
                    "diagnostics_only": True,
                    "failure_count": 0,
                    "dropped_failure_count": 0,
                    "failures": [],
                },
            )
            diagnostic["failure_count"] = int(diagnostic.get("failure_count", 0) or 0) + 1
            failures = diagnostic.get("failures")
            if isinstance(failures, list) and len(failures) < PRODUCT_PHASE_OBSERVATION_FAILURE_CAPACITY:
                failures.append(
                    {
                        "event": str(event or ""),
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    }
                )
            retained = len(failures) if isinstance(failures, list) else 0
            diagnostic["dropped_failure_count"] = max(
                0, int(diagnostic["failure_count"]) - retained
            )
            warnings.warn(
                "PRODUCT_PHASE_OBSERVATION_FAILED "
                f"event={str(event or '')} error={type(exc).__name__}: {exc}",
                RuntimeWarning,
                stacklevel=2,
            )

    latest_scene_state_peek: Callable[[], Any] | None = None
    scene_state_prefetcher: Callable[[Mapping[str, Any] | None], Any] | None = None
    try:
        emit_product_phase("product_materialization_started")
        # OCR node execution and declarative OCR observers share the same run-scoped
        # adapter registry. Avoid probing system PATH for Tesseract on runs that have
        # neither OCR nodes nor perception/capture nodes/resources.
        if effective_services.ocr_backend_registry is None:
            needs_ocr_registry = (
                any(
                    node.enabled and (node.op == "ocr_read" or node.op == "capture_scene" or "ocr" in str(node.op or ""))
                    for node in effective_compiled.plan.nodes
                )
                or any(
                    str(getattr(res, "resource_type", "") or "") != "output_transport"
                    for res in tuple(getattr(effective_compiled.project, "resources", ()) or ())
                )
            )
            if needs_ocr_registry:
                from automation_studio.runtime_adapters import OCRBackendRegistry

                effective_services = replace(
                    effective_services,
                    ocr_backend_registry=OCRBackendRegistry(),
                )
        from automation_studio.read_only_perception_product import materialize_read_only_perception_product

        read_only_perception_runtime = materialize_read_only_perception_product(
            effective_compiled.project,
            effective_compiled.plan,
            source_blueprint_path=effective_compiled.source_path,
            run_id=str(effective_run_control.run_id),
            external_scene_state_provider_present=services.scene_state_provider is not None,
            window_service=services.capture_window_service,
            windows_capture_module=services.windows_capture_module,
            mss_provider=services.mss_capture_provider,
            telemetry_clock_ns=services.telemetry_clock_ns,
            product_clock=replay_clock,
            ocr_backend_registry=effective_services.ocr_backend_registry,
            capture_provider_registry=services.capture_provider_registry,
            capture_diagnostics_observer=services.capture_diagnostics_observer,
            frame_data_plane_publisher=services.capture_frame_data_plane_publisher,
            scene_state_projection_observer=services.scene_state_projection_observer,
            perception_diagnostics_observer=services.perception_diagnostics_observer,
            observer_activation_context_provider=services.observer_activation_context_provider,
            window_target_lease_provider=services.window_target_lease_provider,
            window_target_lease_validator=services.window_target_lease_validator,
        )
        model_runtime = read_only_perception_runtime.model_runtime
        capture_runtime = read_only_perception_runtime.capture_runtime
        if capture_runtime is not None:
            latest_scene_state_peek = capture_runtime.latest_scene_state_peek
            scene_state_prefetcher = capture_runtime.scene_state_prefetcher
            effective_services = replace(
                effective_services,
                scene_state_provider=capture_runtime.scene_state_provider,
                observation_barrier_awaiter=capture_runtime.observation_barrier_awaiter,
                # OCR must subscribe to/reuse an already-materialized canonical
                # capture producer when one exists.  It may materialize its own
                # run-scoped provider only when this run has no capture runtime.
                ocr_capture_provider=(
                    effective_services.ocr_capture_provider
                    or getattr(capture_runtime, "provider", None)
                ),
                yolo_capture_provider=(
                    effective_services.yolo_capture_provider
                    or getattr(capture_runtime, "provider", None)
                ),
            )
            materialization_fact = getattr(read_only_perception_runtime, "materialization_fact", None)
            if callable(materialization_fact):
                emit_product_phase(
                    "product_capture_materialized",
                    facts={"capture_backend_product": materialization_fact()},
                )

        if effective_services.scene_state_provider is not None:
            provider_owner = getattr(effective_services.scene_state_provider, "__self__", None)
            if latest_scene_state_peek is None:
                candidate = getattr(provider_owner, "peek_latest_scene_state", None)
                if callable(candidate):
                    latest_scene_state_peek = candidate
            if scene_state_prefetcher is None:
                candidate = getattr(provider_owner, "retain_latest_scene_state_for_next_provider", None)
                if callable(candidate):
                    scene_state_prefetcher = candidate

        from automation_studio.desktop_actuation_product import materialize_desktop_actuation_product

        compiled_actuation_materializer = effective_services.compiled_actuation_service_materializer
        if compiled_actuation_materializer is not None:
            materialized_services = compiled_actuation_materializer(
                effective_compiled,
                str(effective_run_control.run_id),
                effective_services,
            )
            if not isinstance(materialized_services, RuntimeServiceBundle):
                raise TypeError(
                    "compiled actuation service materializer must return RuntimeServiceBundle"
                )
            effective_services = materialized_services
            diagnostics["compiled_actuation_service_materializer"] = {
                "schema": "compiled_actuation_service_materializer_v0_1",
                "present": True,
                "plan_mutation_authority": False,
                "runner_authority": False,
                "input_dispatch_authority": False,
                "second_runtime": False,
            }

        scope = effective_compiled.plan.settings.get("execution_scope", "WINDOW")
        lifecycle = effective_services.desktop_target_lifecycle
        real_input = bool(effective_compiled.plan.settings.get("real_input"))
        has_handoff = lifecycle is not None and any(
            node.enabled and node.op == "desktop_consume_target_binding" for node in effective_compiled.plan.nodes
        )
        scoped_handoff = has_handoff and scope in {"DISPLAY", "DESKTOP"}
        if scoped_handoff and capture_runtime is None:
            raise RuntimeError("DESKTOP_HANDOFF_CAPTURE_SOURCE_REQUIRED")

        if not bool(self_check):
            from automation_studio.canonical_ocr_product import (
                materialize_canonical_ocr_product,
            )

            ocr_runtime = materialize_canonical_ocr_product(
                effective_compiled.plan,
                existing_executor=effective_services.ocr_executor,
                backend_registry=effective_services.ocr_backend_registry,
                capture_provider=effective_services.ocr_capture_provider,
                capture_provider_registry=effective_services.capture_provider_registry,
                window_service=effective_services.capture_window_service,
                windows_capture_module=effective_services.windows_capture_module,
                mss_provider=effective_services.mss_capture_provider,
                window_target_lease_provider=effective_services.window_target_lease_provider,
                window_target_lease_validator=effective_services.window_target_lease_validator,
                active_target_client=(lambda: desktop_handoff.observation_context()) if scoped_handoff else None,
            )
            if ocr_runtime is not None:
                effective_services = replace(
                    effective_services,
                    ocr_executor=ocr_runtime.executor,
                )
                diagnostics["canonical_ocr_product"] = ocr_runtime.summary()

            from automation_studio.canonical_yolo_product import materialize_canonical_yolo_product

            yolo_runtime = materialize_canonical_yolo_product(
                effective_compiled,
                effective_services,
                source_blueprint_path=effective_compiled.source_path,
                existing_executor=effective_services.yolo_executor,
                backend_registry=effective_services.yolo_backend_registry,
                capture_provider=effective_services.yolo_capture_provider,
                active_target_client=(lambda: desktop_handoff.observation_context()) if scoped_handoff else None,
            )
            if yolo_runtime is not None:
                effective_services = replace(effective_services, yolo_executor=yolo_runtime.executor)
                diagnostics["canonical_yolo_product"] = yolo_runtime.summary()

        if not bool(self_check):
            from automation_studio.classic_vision_product import materialize_classic_vision_product
            classic_vision_runtime = materialize_classic_vision_product(
                effective_compiled, effective_services,
                cancelled=lambda: bool(effective_run_control.snapshot().get('cancel_requested')
                    or effective_run_control.snapshot().get('stop_requested')
                    or (effective_run_control.snapshot().get('run_timeout_ms', 0) > 0
                        and effective_run_control.snapshot().get('elapsed_ms', 0)
                            >= effective_run_control.snapshot()['run_timeout_ms'])),
                wait=lambda seconds: effective_run_control.sleep(seconds, detail='classic_vision_wait'),
                shared_capture=capture_runtime,
            )
            if classic_vision_runtime is not None:
                effective_services = replace(
                    effective_services,
                    probe_executor=effective_services.probe_executor or classic_vision_runtime,
                    watcher_probe_executor=effective_services.watcher_probe_executor or classic_vision_runtime,
                )
                diagnostics['canonical_classic_vision_product'] = classic_vision_runtime.summary()

        effective_services, live_template_probe = _materialize_live_template_probe_executor(
            effective_compiled,
            effective_services,
        )
        if live_template_probe:
            diagnostics[LIVE_TEMPLATE_PROBE_DIAGNOSTIC_KEY] = live_template_probe

        def _canonical_cancel_requested() -> bool:
            snapshot = effective_run_control.snapshot()
            return bool(snapshot.get("cancel_requested", False) or snapshot.get("stop_requested", False))

        actuation_runtime = materialize_desktop_actuation_product(
            effective_compiled.plan,
            run_id=str(effective_run_control.run_id),
            scene_state_provider=effective_services.scene_state_provider,
            input_service=effective_services.input_service,
            external_integration_host=effective_services.external_integration_host,
            sleep_fn=effective_services.input_sleep_fn or __import__("time").sleep,
            existing_goal_dispatch_executor=effective_services.goal_dispatch_executor,
            existing_input_executor=effective_services.input_executor,
            replay_monotonic_fn=replay_clock,
            dry_run_input_requested=(
                effective_services.dry_run_input_requested
                and "input_executor" in declared_requirements.required_host_capabilities
            ),
            external_input_authorization=effective_services.external_input_authorization,
            atomic_input_authorization=effective_services.atomic_input_authorization,
            supervised_desktop_authorization=effective_services.supervised_desktop_authorization,
            input_window_service=(
                effective_services.input_window_service
                if effective_services.input_window_service is not None
                else effective_services.capture_window_service
            ),
            window_target_lease_provider=effective_services.window_target_lease_provider,
            window_target_lease_validator=effective_services.window_target_lease_validator,
            now_ms=effective_services.input_now_ms,
            latest_scene_state_peek=latest_scene_state_peek,
            fresh_scene_state_awaiter=effective_services.observation_barrier_awaiter,
            cancel_requested=_canonical_cancel_requested,
            emergency_stop_requested=effective_services.supervised_desktop_emergency_stop_requested,
            human_takeover_requested=effective_services.supervised_desktop_human_takeover_requested,
            live_control_diagnostics_observer=effective_services.live_control_diagnostics_observer,
            desktop_scope_geometry=(
                capture_runtime.provider.current_scope_geometry
                if capture_runtime is not None
                and effective_compiled.plan.settings.get("execution_scope") in {"DISPLAY", "DESKTOP"}
                else None
            ),
            host_physical_hid_ownership=effective_services.physical_hid_input_ownership,
            strategy_utility_projector=effective_services.strategy_utility_projector,
        )
        input_runtime = actuation_runtime.generic_runtime
        atomic_input_runtime = actuation_runtime.atomic_runtime
        supervised_desktop_runtime = actuation_runtime.supervised_runtime
        if supervised_desktop_runtime is not None and effective_run_control.watch_during_wait:
            supervised_desktop_runtime.hold_observation = lambda: effective_run_control.observe_watch(
                effective_services.scene_state_provider)
        if has_handoff and (scoped_handoff or real_input or effective_compiled.plan.settings.get("real_perception")):
            from automation_studio.canonical_post_p_services import CanonicalDesktopTargetHandoff

            desktop_handoff = CanonicalDesktopTargetHandoff(
                scope=scope, window_service=effective_services.input_window_service,
                capture=capture_runtime, actuation=actuation_runtime,
                input_runtime=supervised_desktop_runtime, live=real_input,
                monotonic_fn=replay_clock,
                window_check=effective_services.desktop_handoff_window_check,
            )
            lifecycle.handoff = desktop_handoff.consume
            if scoped_handoff:
                capture_runtime.provider.desktop_handoff = desktop_handoff
                if supervised_desktop_runtime is not None:
                    supervised_desktop_runtime.desktop_handoff = desktop_handoff
        effective_run_control.pause_input_release = actuation_runtime.release_for_pause
        if effective_services.actuation_snapshot_observer is not None:
            try:
                effective_services.actuation_snapshot_observer(
                    actuation_runtime.proprioception_snapshot
                )
            except Exception:
                # Presentation must not affect materialization or input admission.
                pass

        if actuation_runtime.goal_dispatch_executor is not None:
            effective_services = replace(
                effective_services,
                goal_dispatch_executor=actuation_runtime.goal_dispatch_executor,
                goal_dispatch_executor_real_input=bool(actuation_runtime.goal_dispatch_executor_real_input),
            )
        if actuation_runtime.input_executor is not None:
            effective_services = replace(
                effective_services,
                input_executor=actuation_runtime.input_executor,
            )
        diagnostics["desktop_actuation_product"] = actuation_runtime.summary()

        from automation_studio.controller_product import materialize_controller_product

        controller_runtime = materialize_controller_product(
            effective_compiled.plan,
            scene_state_provider=effective_services.scene_state_provider,
            latest_scene_state_peek=latest_scene_state_peek,
            scene_state_prefetcher=scene_state_prefetcher,
            atomic_executor=effective_services.goal_dispatch_executor,
            controller_executor_catalog=effective_services.controller_executor_catalog,
            existing_controller_task_executor=effective_services.controller_task_executor,
            supervised_input_runtime=supervised_desktop_runtime,
            input_sleep_fn=effective_services.input_sleep_fn or time.sleep,
            action_pool_chooser=effective_services.action_pool_chooser,
            # SceneState timestamps are producer-monotonic; do not pass
            # input_now_ms (which may be SupervisedDesktopIO wall clock).
            now_ms=None,
            replay_monotonic_fn=replay_clock,
            strategy_utility_projector=effective_services.strategy_utility_projector,
        )
        if controller_runtime is not None:
            effective_services = replace(
                effective_services,
                controller_task_executor=controller_runtime.registry,
                controller_task_real_input=bool(effective_services.controller_task_real_input),
            )

        available_host_capabilities = runtime_service_host_capabilities(
            effective_services
        )
        materialized_context_issues = runtime_plan_execution_context_issues(
            effective_compiled.plan,
            execution_registry,
            execution_context,
            available_host_capabilities=available_host_capabilities,
        )
        diagnostics["node_execution_context_admission"] = {
            "schema": "node_execution_context_product_admission_v0_1",
            "context": execution_context,
            "required_host_capabilities": list(
                declared_requirements.required_host_capabilities
            ),
            "requirement_claim_count": len(declared_requirements.claims),
            "available_host_capabilities": sorted(available_host_capabilities),
            "issue_count": len(materialized_context_issues),
            "issues": [item.to_dict() for item in materialized_context_issues],
            "runner_started": False,
            "second_runner": False,
        }
        if materialized_context_issues:
            raise NodeExecutionContextAdmissionError(materialized_context_issues)

        emit_product_phase("product_materialization_completed")
        emit_product_phase("product_runner_ready")
        runner_started = True
        from automation_studio.hud_live_activity import is_hud_live_activity_active, record_hud_run_state

        _hud_project_name = str(effective_compiled.project.name or "")
        _hud_source_path = str(effective_compiled.source_path or "")
        record_hud_run_state(
            run_id=str(effective_run_control.run_id or ""),
            project_name=_hud_project_name,
            source_blueprint_path=_hud_source_path,
            active=True,
            state="running",
            dry_run=not real_input,
            real_input=bool(real_input),
            force=True,
        )
        _fenced_runtime_callback = terminal_fenced_callback(runtime_event_callback)

        def _hud_wrapped_runtime_callback(payload: dict[str, Any]) -> None:
            if isinstance(payload, Mapping) and payload.get("event") in {"node_enter", "node_exit"}:
                record_hud_run_state(
                    run_id=str(effective_run_control.run_id or ""),
                    project_name=_hud_project_name,
                    source_blueprint_path=_hud_source_path,
                    active=True,
                    state=str(payload.get("state") or "running"),
                    dry_run=not real_input,
                    real_input=bool(real_input),
                    current_node=str(payload.get("node_id") or ""),
                    task_progress=(payload.get("task_progress") if isinstance(payload.get("task_progress"), Mapping) else None),
                )
            if _fenced_runtime_callback is not None:
                _fenced_runtime_callback(payload)
        has_conditional_handoff = any(
            node.enabled and node.op == "default_behavior_handoff" for node in effective_compiled.plan.nodes
        )
        has_recognition_recovery = any(edge.src_port == RECOVERY_PORT for edge in effective_compiled.plan.edges)

        def recovery_admission_check() -> str:
            if supervised_desktop_runtime is not None:
                reason = supervised_desktop_runtime.default_reentry_block_reason()
                if reason:
                    return reason
            if desktop_handoff is not None and desktop_handoff.active is not None:
                try:
                    # Includes identity, foreground, display scope and the host's grant check.
                    desktop_handoff.observation_context()
                except RuntimeError as error:
                    return str(error)
            elif real_input and effective_services.desktop_handoff_window_check is not None:
                window = effective_services.input_window_service.foreground_window()
                return effective_services.desktop_handoff_window_check(window)
            return ""

        result = run_minimal_runtime_plan(
            effective_compiled.plan,
            initial_variable_store=({f"__bounded_cycle_gate__:{resumed_round_gate}": {"started_cycles": verified_round_offset}}
                                    if resumed_round_gate else None),
            max_steps=max_steps,
            self_check=self_check,
            skip_wait=skip_wait,
            probe_executor=effective_services.probe_executor,
            watcher_probe_executor=effective_services.watcher_probe_executor,
            ocr_runtime_enabled=bool(effective_services.ocr_executor is not None),
            ocr_executor=effective_services.ocr_executor,
            yolo_runtime_enabled=effective_services.yolo_executor is not None,
            yolo_executor=effective_services.yolo_executor,
            yolo_watcher_monitor_limited_enabled=yolo_runtime is not None,
            input_executor=effective_services.input_executor,
            action_pool_chooser=effective_services.action_pool_chooser,
            controller_task_executor=effective_services.controller_task_executor,
            controller_task_real_input=bool(effective_services.controller_task_real_input),
            goal_dispatch_executor=effective_services.goal_dispatch_executor,
            goal_dispatch_executor_real_input=bool(effective_services.goal_dispatch_executor_real_input),
            scene_state_provider=effective_services.scene_state_provider,
            observation_barrier_awaiter=effective_services.observation_barrier_awaiter,
            desktop_operator_resolver=effective_services.desktop_operator_resolver,
            desktop_target_admitter=effective_services.desktop_target_admitter,
            desktop_target_consumer=effective_services.desktop_target_consumer,
            desktop_operator_recovery_resolver=effective_services.desktop_operator_recovery_resolver,
            desktop_recovery_confirmer=effective_services.desktop_recovery_confirmer,
            strategy_selector=effective_services.strategy_selector,
            strategy_utility_projector=effective_services.strategy_utility_projector,
            strategy_episode_committer=effective_services.strategy_episode_committer,
            strategy_candidate_episode_committer=effective_services.strategy_candidate_episode_committer,
            strategy_episode_checkpoint_committer=effective_services.strategy_episode_checkpoint_committer,
            strategy_commit_confirmer=effective_services.strategy_commit_confirmer,
            natural_language_goal_adapter=effective_services.natural_language_goal_adapter,
            inflight_task_emergency_release=effective_services.inflight_task_emergency_release,
            global_watcher_scheduler_enabled=(
                not self_check and bool(effective_compiled.plan.meta.get("global_watcher_scheduler_enabled"))
                and any(watcher.enabled for watcher in effective_compiled.plan.watchers)
            ),
            global_watcher_allow_jump=False,
            conditional_handoff_release=(actuation_runtime.release_held_input
                                         if has_conditional_handoff or has_recognition_recovery else None),
            default_reentry_block_reason=(
                supervised_desktop_runtime.default_reentry_block_reason
                if has_conditional_handoff and supervised_desktop_runtime is not None else None
            ),
            recovery_admission_check=recovery_admission_check if has_recognition_recovery else None,
            controlled_workspace_executor=effective_services.controlled_workspace_executor,
            telemetry_clock_ns=effective_services.telemetry_clock_ns,
            replay_monotonic_fn=replay_clock,
            run_control=effective_run_control,
            run_timeout_ms=run_timeout_ms,
            runtime_event_callback=(
                _hud_wrapped_runtime_callback
                if (_fenced_runtime_callback is not None or is_hud_live_activity_active())
                else None
            ),
            runtime_audit_event_callback=terminal_fenced_callback(runtime_audit_event_callback),
            runtime_audit_event_filter=runtime_audit_event_filter,
            execution_evidence_sink=effective_services.execution_evidence_sink,
        )
        if ocr_runtime is not None:
            diagnostics["canonical_ocr_product"] = ocr_runtime.summary()
    except Exception as exc:
        if ocr_runtime is not None:
            diagnostics["canonical_ocr_product"] = ocr_runtime.summary()
        if not runner_started:
            emit_product_phase(
                "product_materialization_failed",
                detail=f"{type(exc).__name__}: {exc}",
            )
        snapshot = effective_run_control.snapshot()
        if not bool(snapshot.get("terminal", False)):
            effective_run_control.finish(
                "failed",
                f"product_host_exception:{type(exc).__name__}:{exc}",
            )
        raise
    finally:
        cleanup_items: list[dict[str, Any]] = []
        terminal_input_release_confirmed = True

        def _cleanup_one(name: str, diagnostic_key: str, runtime: Any | None) -> None:
            nonlocal terminal_input_release_confirmed
            row: dict[str, Any] = {
                "name": name,
                "diagnostic_key": diagnostic_key,
                "present": runtime is not None,
                "close_attempted": False,
                "close_ok": True,
                "close_error": "",
                "summary_attempted": False,
                "summary_ok": True,
                "summary_error": "",
                "terminal_input_release_confirmed": None,
                "cleanup_ok": True,
            }
            cleanup_items.append(row)
            if runtime is None:
                return

            row["close_attempted"] = True
            try:
                runtime.close()
            except Exception as exc:
                row["close_ok"] = False
                row["close_error"] = f"{type(exc).__name__}: {exc}"

            row["summary_attempted"] = True
            summary: dict[str, Any] | None = None
            try:
                raw_summary = runtime.summary()
                summary = dict(raw_summary or {})
                diagnostics[diagnostic_key] = summary
            except Exception as exc:
                row["summary_ok"] = False
                row["summary_error"] = f"{type(exc).__name__}: {exc}"

            if name in {"supervised_input", "generic_input", "atomic_input"}:
                if not row["close_ok"] or summary is None:
                    release_confirmed = False
                else:
                    release_confirmed = bool(
                        summary.get("terminal_input_release_confirmed", False)
                    )
                row["terminal_input_release_confirmed"] = release_confirmed
                terminal_input_release_confirmed = (
                    terminal_input_release_confirmed and release_confirmed
                )

            row["cleanup_ok"] = bool(
                row["close_ok"]
                and row["summary_ok"]
                and row["terminal_input_release_confirmed"] is not False
            )

        # Order remains deliberate, but each participant is isolated so one cleanup
        # failure can never prevent later run-scoped resources from being attempted.
        effective_run_control.pause_input_release = None
        _cleanup_one("controller", "controller_product", controller_runtime)
        _cleanup_one("supervised_input", "supervised_desktop_io", supervised_desktop_runtime)
        _cleanup_one("generic_input", "generic_input_product", input_runtime)
        _cleanup_one("atomic_input", "atomic_input_product", atomic_input_runtime)
        # OCR may own a run-scoped WGC/MSS provider when no canonical capture
        # producer existed.  When it reused capture_runtime.provider, close() is
        # intentionally a no-op for that externally-owned producer.
        _cleanup_one("ocr", "canonical_ocr_product", ocr_runtime)
        if yolo_runtime is not None:
            _cleanup_one("yolo", "canonical_yolo_product", yolo_runtime)
        _cleanup_one("classic_vision", "canonical_classic_vision_product", classic_vision_runtime)
        _cleanup_one("capture", "capture_backend_product", capture_runtime)
        _cleanup_one("model", "approved_model_runtime", model_runtime)

        if actuation_runtime is not None:
            diagnostics["desktop_actuation_product"] = actuation_runtime.summary()

        cleanup_complete = all(bool(item.get("cleanup_ok", False)) for item in cleanup_items)
        cleanup_receipt = {
            "schema": CANONICAL_TERMINAL_CLEANUP_SCHEMA,
            "contract": CANONICAL_TERMINAL_CLEANUP_CONTRACT,
            "run_id": str(effective_run_control.run_id or ""),
            "cleanup_complete": bool(cleanup_complete),
            "terminal_input_release_confirmed": bool(terminal_input_release_confirmed),
            "participant_count": len(cleanup_items),
            "present_participant_count": sum(1 for item in cleanup_items if item.get("present")),
            "failed_participants": [
                str(item.get("name", ""))
                for item in cleanup_items
                if item.get("present") and not item.get("cleanup_ok")
            ],
            "items": cleanup_items,
            "unique_runner": True,
            "second_runner": False,
        }
        diagnostics[CANONICAL_TERMINAL_CLEANUP_DIAGNOSTIC_KEY] = cleanup_receipt
        if runner_started:
            from automation_studio.hud_live_activity import record_hud_run_state

            record_hud_run_state(
                run_id=str(effective_run_control.run_id or ""),
                project_name=str(effective_compiled.project.name or ""),
                source_blueprint_path=str(effective_compiled.source_path or ""),
                active=False,
                state=str(effective_run_control.snapshot().get("state") or "finished"),
                dry_run=not real_input,
                real_input=bool(real_input),
                force=True,
            )

        # OP3: project one backend-neutral terminal OutputTransport diagnostic from
        # facts already produced by the canonical runtime.  This projection owns no
        # execution/admission authority and must never change the run outcome.
        try:
            from automation_studio.output_transport_execution_diagnostics import (
                OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTIC_KEY,
                project_output_transport_execution,
            )

            diagnostics[OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTIC_KEY] = (
                project_output_transport_execution(
                    diagnostics,
                    run_id=str(effective_run_control.run_id or ""),
                ).to_dict()
            )
        except Exception as exc:
            diagnostics["output_transport_execution_projection_failure"] = {
                "schema": "output_transport_execution_projection_failure_v0_1",
                "error_type": type(exc).__name__,
                "error": str(exc),
                "projection_only": True,
                "execution_semantics_changed": False,
            }

        if effective_services.terminal_cleanup_observer is not None:
            try:
                effective_services.terminal_cleanup_observer(deepcopy(cleanup_receipt))
            except Exception:
                # The observer consumes cleanup truth; it is not cleanup authority.
                pass

        physical_ownership = effective_services.physical_hid_input_ownership
        if (
            effective_services.terminal_release_retry_observer is not None
            and cleanup_receipt["failed_participants"] == ["supervised_input"]
            and not terminal_input_release_confirmed
            and physical_ownership is not None
            and (physical_ownership.held_keys or physical_ownership.held_mouse_buttons)
            and physical_ownership.current_owner == supervised_desktop_runtime.owner
            and supervised_desktop_runtime.real_input
            and supervised_desktop_runtime.closed
            and not supervised_desktop_runtime.input_release_unconfirmed
        ):
            effective_services.terminal_release_retry_observer(
                supervised_desktop_runtime.retry_terminal_release
            )

        if result is not None and not cleanup_complete:
            result.log_lines.append(
                f"[PRODUCT_CLEANUP_INCOMPLETE] failed={cleanup_receipt['failed_participants']} "
                f"input_release={terminal_input_release_confirmed}"
            )
            if result.ok:
                result.ok = False
                result.error = CANONICAL_TERMINAL_CLEANUP_INCOMPLETE
                result.failure_provenance = {
                    "origin": "canonical_product_host",
                    "phase": "terminal_cleanup",
                    "service": "run_scoped_cleanup",
                    "error_code": CANONICAL_TERMINAL_CLEANUP_INCOMPLETE,
                    "node_id": "",
                }

    assert result is not None
    def reconcile_terminal_result() -> None:
        prior_state = result.run_state
        result.ok, result.run_state, result.error = effective_run_control.finalize_result(result.ok, result.error)
        snapshot = effective_run_control.snapshot()
        result.run_control = snapshot
        result.control_events = effective_run_control.events_as_dicts()
        result.run_finished_at = str(snapshot.get("finished_at", ""))
        result.run_elapsed_ms = int(snapshot.get("elapsed_ms", 0))
        if result.run_state != prior_state:
            result.trace.append(RuntimeTraceEvent("", "run_control", result.run_state, result.error))

    # Semantic archival consumes the actual cleanup/deadline verdict, never a
    # stale provisional Runner completion. Its own failure is reconciled again.
    reconcile_terminal_result()
    try:
        strategy_terminal_summary = _finalize_strategy_memory_terminal(result)
        if strategy_terminal_summary is not None:
            diagnostics["strategy_terminal_finalization"] = strategy_terminal_summary
    except Exception as exc:
        result.ok = False
        result.error = "STRATEGY_TERMINAL_COMMIT_FAILED"
        result.failure_provenance = {"origin": "canonical_product_host", "phase": "terminal_finalization",
            "service": "strategy_memory", "error_code": "STRATEGY_TERMINAL_COMMIT_FAILED", "node_id": ""}
        result.log_lines.append(f"[PRODUCT_FINALIZER_FAILURE] {type(exc).__name__}:{exc}")
    reconcile_terminal_result()
    for name in ("log_lines", "trace"):
        if name in result.history_retention:
            history = getattr(result, name)
            total = result.history_retention[name]["omitted"] + len(history)
            del history[:-RUN_HISTORY_LIMIT]
            result.history_retention[name] = {"total": total, "retained": len(history),
                                              "omitted": total - len(history)}
    # Publish one truthful Runner terminal event, after all product-owned
    # cleanup/finalizers. Intermediate input/node history is never rewritten.
    for callback, event in pending_terminal_events:
        event.update(state=result.run_state, detail=result.error or result.run_state)
        try:
            callback(event)
        except Exception:
            pass  # existing read-only observer isolation
    product_run_identity = {
        "schema": "blueprint_product_run_identity_v0_1",
        "run_id": str(effective_run_control.run_id),
        "runner_run_id": str(result.run_id or ""),
        "identity_match": str(result.run_id or "") == str(effective_run_control.run_id),
        "run_control": effective_run_control.snapshot(),
    }
    return BlueprintProductRun(
        compiled=effective_compiled,
        result=result,
        service_diagnostics=diagnostics,
        product_run_identity=product_run_identity,
    )

def run_saved_blueprint_product(
    project_path: str | Path,
    *,
    registry: NodeRegistry | None = None,
    services: RuntimeServiceBundle | None = None,
    max_steps: int = 100,
    run_timeout_ms: int | None = None,
    run_control: RunControl | None = None,
    runtime_event_callback: Callable[[dict[str, Any]], None] | None = None,
    product_phase_callback: Callable[[dict[str, Any]], None] | None = None,
    execution_settings: dict[str, Any] | None = None,
    self_check: bool = False,
    skip_wait: bool = False,
    observation_layer_paths: Sequence[str | Path] | None = None,
) -> BlueprintProductRun:
    compiled = compile_saved_blueprint_product(
        project_path,
        registry=registry,
        observation_layer_paths=observation_layer_paths,
    )
    return run_compiled_blueprint_product(
        compiled,
        services=services,
        max_steps=max_steps,
        run_timeout_ms=run_timeout_ms,
        run_control=run_control,
        runtime_event_callback=runtime_event_callback,
        product_phase_callback=product_phase_callback,
        execution_settings=execution_settings,
        self_check=self_check,
        skip_wait=skip_wait,
    )
