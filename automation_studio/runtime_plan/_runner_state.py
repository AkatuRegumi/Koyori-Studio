"""Run-scoped contracts, resources, histories and callbacks."""
from __future__ import annotations

import inspect
import threading
import time
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, ClassVar, List, Mapping

from automation_studio.active_goal_dispatch import GoalDispatchReceipt
from automation_studio.capability_invocation_lifecycle import CapabilityInvocationLifecycleManager
from automation_studio.deterministic_desktop_operator import (
    DesktopOperatorResolutionResult,
    DesktopRecoveryConfirmationResult,
    DesktopTargetConsumptionResult,
    DesktopTargetRecoveryResult,
)
from automation_studio.global_watcher_scheduler import (
    GLOBAL_WATCHER_ALLOWED_OPS,
    GLOBAL_WATCHER_HANDOFF_ACTION,
    GlobalWatcherScheduler,
    GlobalWatcherTrigger,
)
from automation_studio.input_backend_registry import RELATIVE_MOUSE_MOVE
from automation_studio.natural_language_goal_adapter import NaturalLanguageGoalAdapterResult
from automation_studio.observation_barrier import (
    frame_identity_from_action_receipt,
    frame_identity_from_scene_state,
)
from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
    output_dispatch_lifecycle_snapshot,
)
from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics
from automation_studio.scene_state_source import RuntimeSceneStateSourceResult
from automation_studio.strategy_memory import (
    StrategyEpisodeCommitResult,
    StrategyMemoryConfirmationResult,
    StrategySelectionResult,
)

from .capture_contract import FrameSnapshot
from .controller_task import RuntimeControllerTaskResult, normalize_controller_task_result
from .detection_bus_preflight import DetectionBusPrototype
from .event_bus import EventBus
from .inflight_task import ControllerTaskCancellationToken, RunnerInFlightTaskSupervisor
from .models import RuntimeNode, RuntimePlan
from .ocr_runtime import OCRExecutor, OCR_RUNTIME_OP, OCR_WATCHER_OP, build_ocr_backend_request
from .recognition_flight_recorder import RecognitionFlightRecorder
from .run_control import RunControl, create_run_control
from .run_history import DETECTION_HISTORY_LIMIT, RUN_HISTORY_LIMIT, RunHistory
from .state_machine import StateMachineRuntime
from .task_progress import TaskProgressRecorder
from .yolo_runtime import YOLOExecutor, YOLO_RUNTIME_OP, YOLO_WATCHER_OP, build_yolo_backend_request


@dataclass
class RuntimeProbeResult:
    """Result returned by a real probe executor.

    The minimal runner stays UI/service agnostic.  When the Qt workbench wants
    real vision execution, it provides a probe_executor callback that returns
    this small structured result.  Later Runner v2 can replace this bridge
    without changing RuntimePlan.
    """

    ok: bool
    matched: bool
    detail: str = ""
    recognition_result: dict[str, Any] | None = None
    frame: FrameSnapshot | None = field(default=None, repr=False, compare=False)


ProbeExecutor = Callable[[RuntimeNode, RuntimePlan], RuntimeProbeResult]
DesktopOperatorResolver = Callable[
    [dict[str, Any], dict[str, Any], str, str, str],
    DesktopOperatorResolutionResult,
]
DesktopTargetConsumer = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any], str, str, str],
    DesktopTargetConsumptionResult,
]
DesktopTargetAdmitter = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any]],
    Any,
]
DesktopOperatorRecoveryResolver = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any], str, str, str],
    DesktopTargetRecoveryResult,
]
DesktopRecoveryConfirmer = Callable[
    [dict[str, Any], dict[str, Any]], DesktopRecoveryConfirmationResult
]
StrategySelector = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any], str, str, str],
    StrategySelectionResult,
]
StrategyUtilityProjector = Callable[[Any, Any | None], Any]
NaturalLanguageGoalAdapter = Callable[
    [dict[str, Any], dict[str, Any], str, str, str],
    NaturalLanguageGoalAdapterResult,
]
StrategyEpisodeCommitter = Callable[
    [
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        str,
        str,
        str,
    ],
    StrategyEpisodeCommitResult,
]
StrategyCandidateEpisodeCommitter = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any], str, str, str],
    StrategyEpisodeCommitResult,
]
StrategyCommitConfirmer = Callable[
    [dict[str, Any], dict[str, Any]], StrategyMemoryConfirmationResult
]


@dataclass
class RuntimeInputResult:
    """Result returned by an input executor bridge.

    V4.13 keeps the minimal runner service-agnostic.  The Qt workbench may
    provide an input_executor that returns this wrapper around InputResult v0.
    """

    ok: bool
    detail: str = ""
    input_result: dict[str, Any] | None = None


InputExecutor = Callable[..., RuntimeInputResult]
RuntimeEventCallback = Callable[[dict[str, Any]], None]
RuntimeEventFilter = Callable[[str], bool]
ControlledSubBlueprintCallExecutor = Callable[..., dict[str, Any]]
ControllerTaskEventCallback = Callable[[dict[str, Any]], None]
ControllerTaskExecutor = Callable[..., RuntimeControllerTaskResult | dict[str, Any]]
GoalDispatchExecutor = Callable[..., GoalDispatchReceipt | dict[str, Any]]
SceneStateProvider = Callable[..., RuntimeSceneStateSourceResult | dict[str, Any]]
ObservationBarrierAwaiter = Callable[..., dict[str, Any]]
InFlightTaskEmergencyRelease = Callable[..., dict[str, Any] | bool]
ControlledWorkspaceExecutor = Callable[..., Mapping[str, Any]]

@dataclass
class RuntimeTraceEvent:
    node_id: str
    op: str
    outcome: str
    detail: str = ""
    provenance: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = {
            "node_id": self.node_id,
            "op": self.op,
            "outcome": self.outcome,
            "detail": self.detail,
        }
        if self.provenance:
            data["provenance"] = dict(self.provenance)
        return data


@dataclass
class RuntimeRunResult:
    ok: bool
    visited: List[str] = field(default_factory=list)
    log_lines: List[str] = field(default_factory=list)
    trace: List[RuntimeTraceEvent] = field(default_factory=list)
    error: str = ""
    mode: str = "normal"
    recognition_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    input_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    data_outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    action_targets: dict[str, dict[str, Any]] = field(default_factory=dict)
    variable_store: dict[str, Any] = field(default_factory=dict)
    timer_store: dict[str, float] = field(default_factory=dict)
    run_id: str = ""
    run_state: str = ""
    run_started_at: str = ""
    run_finished_at: str = ""
    run_elapsed_ms: int = 0
    run_control: dict[str, Any] = field(default_factory=dict)
    control_events: list[dict[str, Any]] = field(default_factory=list)
    detection_events: list[dict[str, Any]] = field(default_factory=list)
    event_bus: dict[str, Any] = field(default_factory=dict)
    detection_bus_v2: dict[str, Any] = field(default_factory=dict)
    detection_bus_v2_events: list[dict[str, Any]] = field(default_factory=list)
    detection_bus_v2_publish_results: list[dict[str, Any]] = field(default_factory=list)
    detection_bus_v2_monitor_results: list[dict[str, Any]] = field(default_factory=list)
    state_machine: dict[str, Any] = field(default_factory=dict)
    monitor_scope: dict[str, Any] = field(default_factory=dict)
    subblueprint_call_results: list[dict[str, Any]] = field(default_factory=list)
    subblueprint_call_stack_events: list[dict[str, Any]] = field(default_factory=list)
    subblueprint_control_diagnostics: list[dict[str, Any]] = field(default_factory=list)
    subblueprint_call_stack_empty: bool = True
    subblueprint_cross_document_debug: dict[str, Any] = field(default_factory=dict)
    global_watcher_scheduler: dict[str, Any] = field(default_factory=dict)
    ocr_runtime: dict[str, Any] = field(default_factory=dict)
    yolo_runtime: dict[str, Any] = field(default_factory=dict)
    controller_task_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    goal_dispatch_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    inflight_task: dict[str, Any] = field(default_factory=dict)
    hierarchical_provenance: dict[str, Any] = field(default_factory=dict)
    terminal_result_provenance: dict[str, str] = field(default_factory=dict)
    failure_provenance: dict[str, Any] = field(default_factory=dict)
    receipt_provenance: dict[str, str] = field(default_factory=dict)
    capability_invocation_frames: list[dict[str, Any]] = field(default_factory=list)
    capability_invocation_results: list[dict[str, Any]] = field(default_factory=list)
    capability_invocation_receipts: list[dict[str, Any]] = field(default_factory=list)
    capability_cleanup_receipts: list[dict[str, Any]] = field(default_factory=list)
    capability_invocation_stack_empty: bool = True
    capability_service_registry: dict[str, Any] = field(default_factory=dict)
    capability_service_leases: list[dict[str, Any]] = field(default_factory=list)
    capability_service_resolution_receipts: list[dict[str, Any]] = field(default_factory=list)
    capability_service_leases_empty: bool = True
    desktop_operator_resolutions: list[dict[str, Any]] = field(default_factory=list)
    target_ready_receipts: list[dict[str, Any]] = field(default_factory=list)
    target_health_snapshots: list[dict[str, Any]] = field(default_factory=list)
    resolved_target_bindings: list[dict[str, Any]] = field(default_factory=list)
    target_consumption_receipts: list[dict[str, Any]] = field(default_factory=list)
    target_unavailable_signals: list[dict[str, Any]] = field(default_factory=list)
    target_recovery_requests: list[dict[str, Any]] = field(default_factory=list)
    target_recovery_receipts: list[dict[str, Any]] = field(default_factory=list)
    desktop_target_recoveries: list[dict[str, Any]] = field(default_factory=list)
    desktop_recovery_confirmations: list[dict[str, Any]] = field(default_factory=list)
    strategy_selections: list[dict[str, Any]] = field(default_factory=list)
    strategy_episode_receipts: list[dict[str, Any]] = field(default_factory=list)
    strategy_memory_commit_receipts: list[dict[str, Any]] = field(default_factory=list)
    strategy_memory_confirmations: list[dict[str, Any]] = field(default_factory=list)
    natural_language_goal_adapter_results: list[dict[str, Any]] = field(default_factory=list)
    goal_adapter_receipts: list[dict[str, Any]] = field(default_factory=list)
    adapted_goal_requests: list[dict[str, Any]] = field(default_factory=list)
    adapted_target_descriptors: list[dict[str, Any]] = field(default_factory=list)
    history_retention: dict[str, dict[str, int]] = field(default_factory=dict)
    run_budget: dict[str, Any] = field(default_factory=dict)
    goal_feedback_counts: dict[str, int] = field(default_factory=dict)
    condition_handoff_counts: dict[str, int] = field(default_factory=dict)
    skill_dispatch_receipt_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    orchestrator_episode_results: list[dict[str, Any]] = field(default_factory=list)
    orchestrator_episode_summary: dict[str, Any] = field(default_factory=dict)
    recognition_health: dict[str, Any] = field(default_factory=dict)
    task_progress: dict[str, Any] = field(default_factory=dict)
    task_verification: dict[str, Any] = field(default_factory=dict)
    # Optional JPEGs are host-local until the canonical report writer publishes them.
    recognition_snapshot_jpegs: ClassVar[tuple[bytes, ...]] = ()


def _real_observation_required(
    plan: RuntimePlan | None,
    *,
    self_check: bool,
    probe_executor: ProbeExecutor | None = None,
    scene_state_provider: SceneStateProvider | None = None,
) -> bool:
    if self_check:
        return False
    settings = dict(getattr(plan, "settings", {}) or {}) if plan is not None else {}
    return bool(
        probe_executor is not None
        or scene_state_provider is not None
        or settings.get("real_input")
        or settings.get("real_perception")
        or settings.get("dry_run") is False
    )


@dataclass(slots=True)
class _StepResult:
    """A node outcome. Only the main loop follows its route and checks recovery."""
    outcome: str = "success"
    detail: str = ""
    controlled_route_next_node_override: str | None = None
    explicit_terminal_failure_reason: str = ""
    evaluated_recognition_miss: bool = False
    target_from_miss: bool = False


@dataclass(slots=True)
class _Jump:
    """A legacy edge whose node trace is already complete."""
    next_node: str


@dataclass(slots=True)
class _Stop:
    """Request terminal settlement at the Runner's single exit boundary."""
    ok: bool
    error: str = ""
    terminal_outcome: str = ""
    failure_diagnostic: dict[str, Any] | None = None
    failure_provenance: dict[str, Any] | None = None


_NodeOutcome = _StepResult | _Jump | _Stop


PROBE_OPS = frozenset({"template_match", "wait_template_match", "multi_template_match", "wait_multi_template_match", "color_match", "wait_color_match", "multi_color_match", "wait_multi_color_match"})


OCR_OPS = frozenset({OCR_RUNTIME_OP, OCR_WATCHER_OP})


YOLO_OPS = frozenset({YOLO_RUNTIME_OP, YOLO_WATCHER_OP})


WATCHER_OPS = frozenset({"watcher_template_match", "watcher_multi_template_match", "watcher_color_match", "watcher_multi_color_match", OCR_WATCHER_OP, YOLO_WATCHER_OP})


MONITOR_OPS = frozenset({"monitor_poll_once", "monitor_wait_event"})


INPUT_OPS = frozenset({"key_press", "key_down", "key_up", "mouse_move", "mouse_click", "mouse_down", "mouse_up"})


ACTION_TARGET_INPUT_OPS = frozenset({"click_target", "move_to_target"})


COMPLEX_TARGET_INPUT_OPS = frozenset({"click_target_adv", "double_click_target", "press_target", "drag_target", "scroll_target"})


COMPLEX_DESKTOP_INPUT_OPS = frozenset({"hotkey", "key_sequence", "type_text", RELATIVE_MOUSE_MOVE})


EXTERNAL_NATIVE_INPUT_OPS = frozenset({"external_capability_invoke"})


@dataclass(kw_only=True, eq=False, repr=False)
class _RunnerContext:
    """One invocation's bindings and mutable state. Never shared between runs."""

    mock_probe: Callable[..., tuple[bool, str, dict[str, Any]]]
    plan: RuntimePlan
    max_steps: int
    self_check: bool
    skip_wait: bool
    probe_executor: ProbeExecutor | None
    watcher_probe_executor: ProbeExecutor | None
    input_executor: InputExecutor | None
    action_pool_chooser: Callable[..., Any] | None
    controller_task_executor: ControllerTaskExecutor | None
    controller_task_real_input: bool
    goal_dispatch_executor: GoalDispatchExecutor | None
    goal_dispatch_executor_real_input: bool
    scene_state_provider: SceneStateProvider | None
    observation_barrier_awaiter: ObservationBarrierAwaiter | None
    desktop_operator_resolver: DesktopOperatorResolver | None
    desktop_target_admitter: DesktopTargetAdmitter | None
    desktop_target_consumer: DesktopTargetConsumer | None
    desktop_operator_recovery_resolver: DesktopOperatorRecoveryResolver | None
    desktop_recovery_confirmer: DesktopRecoveryConfirmer | None
    strategy_selector: StrategySelector | None
    strategy_utility_projector: StrategyUtilityProjector | None
    strategy_episode_committer: StrategyEpisodeCommitter | None
    strategy_candidate_episode_committer: StrategyCandidateEpisodeCommitter | None
    strategy_episode_checkpoint_committer: Callable[..., Any] | None
    strategy_commit_confirmer: StrategyCommitConfirmer | None
    natural_language_goal_adapter: NaturalLanguageGoalAdapter | None
    inflight_task_emergency_release: InFlightTaskEmergencyRelease | None
    conditional_handoff_release: Callable[[str], bool] | None
    default_reentry_block_reason: Callable[[str], str] | None
    recovery_admission_check: Callable[[], str] | None
    controlled_workspace_executor: ControlledWorkspaceExecutor | None
    telemetry_clock_ns: Callable[[], int] | None
    decision_clock_ms: Callable[[], int | float] | None
    replay_monotonic_fn: Callable[[], float] | None
    run_control: RunControl | None
    run_timeout_ms: int | None
    runtime_event_callback: RuntimeEventCallback | None
    runtime_audit_event_callback: RuntimeEventCallback | None
    runtime_audit_event_filter: RuntimeEventFilter | None
    execution_evidence_sink: Callable[[dict[str, Any]], None] | None
    detection_bus_v2: Any | None
    detection_bus_v2_monitor_query_claim: bool
    detection_bus_v2_monitor_ack_on_legacy_accept: bool
    detection_bus_v2_monitor_result_projection: bool
    detection_bus_v2_monitor_shadow_route_decision: bool
    detection_bus_v2_monitor_controlled_route_feature_flag: bool
    detection_bus_v2_monitor_controlled_route_readiness_passed: bool
    detection_bus_v2_monitor_controlled_route_test_mode: bool
    detection_bus_v2_monitor_controlled_route_fault_injection: str
    detection_bus_v2_monitor_wait_event_dynamic_query_claim: bool
    detection_bus_v2_monitor_wait_event_result_projection: bool
    detection_bus_v2_monitor_wait_event_guarded_ack: bool
    detection_bus_v2_monitor_wait_event_shadow_route_decision: bool
    detection_bus_v2_monitor_wait_event_controlled_route_feature_flag: bool
    detection_bus_v2_monitor_wait_event_controlled_route_readiness_passed: bool
    detection_bus_v2_monitor_wait_event_controlled_route_test_mode: bool
    detection_bus_v2_monitor_wait_event_controlled_route_budget: int
    detection_bus_v2_monitor_wait_event_controlled_route_fault_injection: str
    detection_bus_v2_monitor_wait_event_guarded_ack_fault_injection: str
    detection_bus_v2_monitor_wait_event_claim_lease_ms: int
    initial_variable_store: dict[str, Any] | None
    initial_recognition_results: dict[str, dict[str, Any]] | None
    initial_data_outputs: dict[str, dict[str, Any]] | None
    controlled_subblueprint_call_stack: bool
    subblueprint_call_executor: ControlledSubBlueprintCallExecutor | None
    limited_subblueprint_runtime_candidate: bool
    subblueprint_runtime_execution_foundation: bool
    global_watcher_scheduler_enabled: bool
    global_watcher_allow_jump: bool
    global_watcher_scheduler_max_watchers: int
    global_watcher_scheduler_max_jump_requests: int
    ocr_runtime_enabled: bool
    ocr_watcher_monitor_limited_enabled: bool
    ocr_executor: OCRExecutor | None
    ocr_detection_bus_ttl_ms: int
    yolo_runtime_enabled: bool
    yolo_watcher_monitor_limited_enabled: bool
    yolo_executor: YOLOExecutor | None
    yolo_detection_bus_ttl_ms: int

    def __post_init__(self) -> None:
        self.controlled_route_fault_injection = str(
            self.detection_bus_v2_monitor_controlled_route_fault_injection or ""
        ).strip()
        self.wait_event_controlled_route_fault_injection = str(
            self.detection_bus_v2_monitor_wait_event_controlled_route_fault_injection or ""
        ).strip()
        self.wait_event_controlled_route_budget_limit = max(
            0, int(self.detection_bus_v2_monitor_wait_event_controlled_route_budget or 0)
        )
        self.wait_event_controlled_route_budget_remaining = self.wait_event_controlled_route_budget_limit

        self.nodes = self.plan.node_map()
        self.task_progress = TaskProgressRecorder(self.plan, self.nodes, self.initial_variable_store)
        self.track_task_progress = self.task_progress.enabled
        self.recovering_instance = ""
        self.hierarchical_provenance_enabled = bool(
            self.plan.meta.get("canonical_hierarchical_provenance_closed", False)
            or self.plan.meta.get("canonical_hierarchical_composition", False)
        )
        self.has_scene_entities = any(node.enabled and node.params.get("compiled_scene_entities") for node in self.plan.nodes)
        self.default_handoff_nodes: dict[str, list[str]] = {}
        for node in self.plan.nodes:
            if node.enabled and node.op == "default_behavior_handoff":
                default_node = node.input_bindings["default_dispatch"].source_node
                self.default_handoff_nodes.setdefault(default_node, []).append(node.id)
        self.node_provenance_cache: dict[str, dict[str, str]] = {}
        self.subblueprint_call_map = self.plan.subblueprint_call_map()
        self.current = self.plan.entry_node
        self.pending_nodes: list[str] = []
        self.continuous = self.plan.settings.get("run_budget_mode") == "continuous"
        self.history_limit = RUN_HISTORY_LIMIT if self.continuous else None
        self.durable_evidence_events = {"node_enter", "node_exit", "active_goal_dispatch_resolved",
                                   "controller_task_finished", "state_transition"}
        if self.continuous:
            self.durable_evidence_events.update(("default_handoff_release", "default_handoff_return",
                                            "capability_invocation_terminal"))
        self.visited = RunHistory[str](self.history_limit)
        self.recognition_flight_recorder = RecognitionFlightRecorder()
        self.logs = RunHistory[str](self.history_limit)
        self.trace = RunHistory[RuntimeTraceEvent](self.history_limit)
        self.observation_trace_positions: dict[str, int] = {}
        self.controller_execution_counts: dict[str, int] = {}
        self.goal_feedback_counts: dict[str, int] = {}
        self.condition_handoff_counts: dict[str, int] = {}
        self.skill_dispatch_receipt_counts: dict[str, dict[str, int]] = {}
        telemetry_clock = self.telemetry_clock_ns or time.perf_counter_ns
        self.observation_monotonic = self.replay_monotonic_fn or time.monotonic
        monotonic = self.observation_monotonic
        self.runner_decision_clock_ms = self.decision_clock_ms or (lambda: monotonic() * 1000.0)
        # Optional snapshots are used only by explicit callers that execute one
        # RuntimePlan node at a time while preserving typed runtime outputs.  The
        # default remains a fresh per-run store.
        self.recognition_results: dict[str, dict[str, Any]] = {
            str(key): deepcopy(value)
            for key, value in (self.initial_recognition_results or {}).items()
            if isinstance(value, dict)
        }
        self.input_results: dict[str, dict[str, Any]] = {}
        self.data_outputs: dict[str, dict[str, Any]] = {
            str(key): deepcopy(value)
            for key, value in (self.initial_data_outputs or {}).items()
            if isinstance(value, dict)
        }
        self.action_targets: dict[str, dict[str, Any]] = {}
        self.desktop_operator_resolutions: list[dict[str, Any]] = []
        self.target_consumption_receipts: list[dict[str, Any]] = []
        self.target_unavailable_signals: list[dict[str, Any]] = []
        self.target_recovery_requests: list[dict[str, Any]] = []
        self.target_recovery_receipts: list[dict[str, Any]] = []
        self.desktop_target_recoveries: list[dict[str, Any]] = []
        self.desktop_recovery_confirmations: list[dict[str, Any]] = []
        self.strategy_selections: list[dict[str, Any]] = []
        self.strategy_episode_receipts: list[dict[str, Any]] = []
        self.strategy_memory_commit_receipts: list[dict[str, Any]] = []
        self.strategy_memory_confirmations: list[dict[str, Any]] = []
        self.natural_language_goal_adapter_results: list[dict[str, Any]] = []
        self.goal_adapter_receipts: list[dict[str, Any]] = []
        self.adapted_goal_requests: list[dict[str, Any]] = []
        self.adapted_target_descriptors: list[dict[str, Any]] = []
        self.target_ready_receipts: list[dict[str, Any]] = []
        self.target_health_snapshots: list[dict[str, Any]] = []
        self.resolved_target_bindings: list[dict[str, Any]] = []
        self.variable_store: dict[str, Any] = dict(self.initial_variable_store or {})
        self.scene_source_last_success_by_node: dict[str, dict[str, Any]] = {}
        self.timer_store: dict[str, float] = {}
        self.watcher_states: dict[str, dict[str, Any]] = {}
        self.subblueprint_call_results = RunHistory[dict[str, Any]](self.history_limit)
        self.controller_task_results: dict[str, dict[str, Any]] = {}
        self.controller_task_results_total = 0
        self.controller_task_results_omitted = 0
        self.goal_dispatch_results: dict[str, dict[str, Any]] = {}
        self.bounded_dispatch_receipt_ids: set[str] = set()
        self.blocked_replacement_barrier: dict[str, Any] | None = None
        self.inflight_task_supervisor = RunnerInFlightTaskSupervisor(
            emergency_release=self.inflight_task_emergency_release,
            history_limit=self.history_limit,
        )
        self.orchestrator_episode_results = RunHistory[dict[str, Any]](self.history_limit)
        self.orchestrator_cas_durations_ms = RunHistory[float](self.history_limit or 1024)
        self.orchestrator_episode_counters: dict[str, Any] = {
            "total_episodes": 0,
            "verified_count": 0,
            "rejected_count": 0,
            "unknown_count": 0,
            "handoff_count": 0,
            "stage_cycle_count": 0,
            "intent_cycle_count": 0,
            "learnable_eligible_count": 0,
            "committed_count": 0,
            "idempotent_count": 0,
            "commit_failed_count": 0,
            "commit_failure_reasons": {},
            "aborted_inflight_count": 0,
            "unclean_input_count": 0,
            "proof_backed_count": 0,
            "causal_proof_chain_hash": "",
            "cas_commit_count": 0,
            "cas_duration_sum_ms": 0.0,
            "by_stage": {},
            "by_watcher": {},
            "by_strategy": {},
        }
        self.active_stage_cycle: dict[str, Any] | None = None
        self.active_handoff_episode: dict[str, Any] | None = None
        self.active_intent_cycle: dict[str, Any] | None = None
        self.latest_fresh_observation: dict[str, Any] | None = None
        self.decision_channel_state: dict[str, dict[str, Any]] = {}
        self.stage_cycle_seq = 0
        self.handoff_episode_seq = 0
        self.intent_cycle_seq = 0
        self.pool_cooldown_store = getattr(self.controller_task_executor, "weighted_action_pool_cooldowns", None)
        if not isinstance(self.pool_cooldown_store, dict):
            self.pool_cooldown_store = {}
        self.pool_cooldown_lock = getattr(self.controller_task_executor, "weighted_action_pool_lock", None)
        if self.pool_cooldown_lock is None:
            self.pool_cooldown_lock = threading.Lock()
        self.minimap_route_states: dict[str, dict[str, Any]] = {}
        self.subblueprint_call_stack_events = RunHistory[dict[str, Any]](self.history_limit)
        self.subblueprint_control_diagnostics = RunHistory[dict[str, Any]](self.history_limit)
        self.subblueprint_call_stack: list[str] = []
        self.real_observation = _real_observation_required(
            self.plan,
            self_check=self.self_check,
            probe_executor=self.probe_executor,
            scene_state_provider=self.scene_state_provider,
        )
        self.mode = (
            "subblueprint_runtime_execution_foundation"
            if self.subblueprint_runtime_execution_foundation and self.controlled_subblueprint_call_stack and self.plan.subblueprint_calls
            else (
                "subblueprint_limited_runtime_candidate"
                if self.limited_subblueprint_runtime_candidate and self.controlled_subblueprint_call_stack and self.plan.subblueprint_calls
                else (
                    "subblueprint_controlled_runner_self_check"
                    if self.controlled_subblueprint_call_stack and self.plan.subblueprint_calls
                    else ("self_check" if self.self_check else "normal")
                )
            )
        )
        configured_timeout_ms = self.run_timeout_ms
        if configured_timeout_ms is None:
            try:
                configured_timeout_ms = int(float(self.plan.settings.get("run_timeout_ms", 0) or 0))
            except Exception:
                configured_timeout_ms = 0
        self.control = self.run_control or create_run_control(run_timeout_ms=int(configured_timeout_ms or 0))
        if self.continuous:
            self.control.retain_event_window(RUN_HISTORY_LIMIT)
        self.control.start()
        self.capability_invocation_lifecycle = CapabilityInvocationLifecycleManager(
            self.plan,
            run_id=str(self.control.run_id or ""),
            clock_ns=telemetry_clock,
            history_limit=self.history_limit,
        )
        self.event_ttl_ms = int(self.plan.settings.get("event_ttl_ms", 0) or 0)
        self.event_max_age_ms = int(self.plan.settings.get("event_max_age_ms", 0) or 0)
        self.event_bus = EventBus(run_id=str(self.control.run_id or ""), default_ttl_ms=self.event_ttl_ms, default_max_age_ms=self.event_max_age_ms,
                             history_limit=DETECTION_HISTORY_LIMIT if self.continuous else None)
        self.state_machine = StateMachineRuntime(run_id=str(self.control.run_id or ""), settings=dict(self.plan.settings or {}),
                                            history_limit=self.history_limit)
        self.published_recognition_nodes: set[str] = set()
        self._prepare_observers()
        self.pending_global_watcher_jump = ""
        self.selected_handoff: GlobalWatcherTrigger | None = None
        self.recognition_misses: set[str] = set()
        self.pending_miss_cause: RuntimeTraceEvent | None = None

    def _prepare_observers(self) -> None:
        self.detection_bus_v2_publish_results = RunHistory[dict[str, Any]](self.history_limit)
        self.detection_bus_v2_monitor_results = RunHistory[dict[str, Any]](self.history_limit)
        self.ocr_backend_calls = 0
        self.ocr_backend_failures = 0
        self.ocr_backend_elapsed_total_ms = 0.0
        self.ocr_backend_elapsed_max_ms = 0.0
        self.ocr_backend_call_records: list[dict[str, Any]] = []
        self.yolo_backend_calls = 0
        self.yolo_backend_failures = 0
        self.yolo_backend_elapsed_total_ms = 0.0
        self.yolo_backend_elapsed_max_ms = 0.0
        self.yolo_backend_call_records: list[dict[str, Any]] = []
        self.yolo_backend_recoveries = 0
        self.yolo_backend_previous_ok: bool | None = None
        self.yolo_backend_budget_record_count = 0
        self.yolo_backend_budget_exceeded_count = 0
        self.yolo_model_cache_hits = 0
        self.yolo_model_cache_misses = 0
        self.yolo_model_load_count_max = 0
        self.yolo_detect_count_max = 0
        self.logs.append(f"[RUN] run_id={self.control.run_id} state={self.control.state} timeout_ms={self.control.run_timeout_ms}")
        project_global_watcher_requested = bool(self.plan.meta.get("global_watcher_scheduler_enabled", False))
        self.runtime_global_watcher_enabled = bool(self.global_watcher_scheduler_enabled and project_global_watcher_requested)
        self.ocr_node_ids = [node.id for node in self.nodes.values() if str(getattr(node, "op", "") or "") in OCR_OPS and bool(getattr(node, "enabled", True))]
        self.ocr_watcher_node_ids = [node.id for node in self.nodes.values() if str(getattr(node, "op", "") or "") == OCR_WATCHER_OP and bool(getattr(node, "enabled", True))]
        self.runtime_ocr_enabled = bool(self.ocr_runtime_enabled and self.ocr_node_ids)
        self.runtime_ocr_watcher_monitor_enabled = bool(self.ocr_watcher_monitor_limited_enabled and self.ocr_watcher_node_ids)
        self.ocr_runtime_error = ""
        if self.ocr_node_ids and not self.self_check:
            if self.ocr_watcher_node_ids and not bool(self.ocr_watcher_monitor_limited_enabled):
                self.ocr_runtime_error = "OCR_WATCHER_MONITOR_LIMITED_DISABLED"
            elif not bool(self.ocr_runtime_enabled):
                self.ocr_runtime_error = "OCR_RUNTIME_FOUNDATION_DISABLED"
            elif self.ocr_executor is None:
                self.ocr_runtime_error = "OCR_RUNTIME_BACKEND_REQUIRED"
            else:
                for ocr_node_id in self.ocr_node_ids:
                    ocr_node = self.nodes.get(ocr_node_id)
                    if ocr_node is None:
                        continue
                    if ocr_node.params.get("active_target_client") and ocr_node.input_bindings.get("region") is None:
                        continue
                    if ocr_node.input_bindings.get("region") is None:
                        self.ocr_runtime_error = f"OCR_RUNTIME_REGION_REQUIRED: {ocr_node_id}"
                        break
                    ocr_request = build_ocr_backend_request(ocr_node, self.plan)
                    if int(ocr_request.region.get("width", 0) or 0) <= 0 or int(ocr_request.region.get("height", 0) or 0) <= 0:
                        self.ocr_runtime_error = f"OCR_RUNTIME_REGION_INVALID: {ocr_node_id}"
                        break
        self.yolo_node_ids = [node.id for node in self.nodes.values() if str(getattr(node, "op", "") or "") in YOLO_OPS and bool(getattr(node, "enabled", True))]
        self.yolo_watcher_node_ids = [node.id for node in self.nodes.values() if str(getattr(node, "op", "") or "") == YOLO_WATCHER_OP and bool(getattr(node, "enabled", True))]
        self.runtime_yolo_enabled = bool(self.yolo_runtime_enabled and self.yolo_node_ids)
        self.runtime_yolo_watcher_monitor_enabled = bool(self.yolo_watcher_monitor_limited_enabled and self.yolo_watcher_node_ids)
        self.yolo_runtime_error = ""
        if self.yolo_node_ids and not self.self_check:
            if self.yolo_watcher_node_ids and not bool(self.yolo_watcher_monitor_limited_enabled):
                self.yolo_runtime_error = "YOLO_WATCHER_MONITOR_LIMITED_DISABLED"
            elif not bool(self.yolo_runtime_enabled):
                self.yolo_runtime_error = "YOLO_RUNTIME_FOUNDATION_DISABLED"
            elif self.yolo_executor is None:
                self.yolo_runtime_error = "YOLO_RUNTIME_BACKEND_REQUIRED"
            else:
                for yolo_node_id in self.yolo_node_ids:
                    yolo_node = self.nodes.get(yolo_node_id)
                    if yolo_node is None:
                        continue
                    if yolo_node.input_bindings.get("model") is None:
                        self.yolo_runtime_error = f"YOLO_RUNTIME_MODEL_REQUIRED: {yolo_node_id}"
                        break
                    yolo_request = build_yolo_backend_request(yolo_node, self.plan)
                    if not any(str(yolo_request.model.get(key, "") or "").strip() for key in ("path", "model_resource_id")):
                        self.yolo_runtime_error = f"YOLO_RUNTIME_MODEL_PATH_REQUIRED: {yolo_node_id}"
                        break
                    if yolo_node.input_bindings.get("region") is not None and (
                        int(yolo_request.region.get("width", 0) or 0) <= 0
                        or int(yolo_request.region.get("height", 0) or 0) <= 0
                    ):
                        self.yolo_runtime_error = f"YOLO_RUNTIME_REGION_INVALID: {yolo_node_id}"
                        break

        # V4.36.0 Global Watcher, V4.36.1 OCR and V4.36.5 YOLO each own a run-scoped
        # DetectionBus mirror when the host did not provide one. The features may
        # share the same run-owned bus, but none creates a background task.
        self.detection_bus_runtime_owner = ""
        if (self.runtime_global_watcher_enabled or self.runtime_ocr_enabled or self.runtime_yolo_enabled) and self.detection_bus_v2 is None:
            default_runtime_ttl = (
                self.yolo_detection_bus_ttl_ms if self.runtime_yolo_enabled
                else (self.ocr_detection_bus_ttl_ms if self.runtime_ocr_enabled else 1000)
            )
            self.detection_bus_v2 = DetectionBusPrototype(
                run_id=str(self.control.run_id or ""),
                default_ttl_ms=max(1, int(self.event_ttl_ms or default_runtime_ttl or 1000)),
            )
            owners = []
            if self.runtime_global_watcher_enabled:
                owners.append("global_watcher")
            if self.runtime_ocr_enabled:
                owners.append("ocr")
            if self.runtime_yolo_enabled:
                owners.append("yolo")
            self.detection_bus_runtime_owner = "+".join(owners)
        self.global_watcher_scheduler = GlobalWatcherScheduler(
            list(getattr(self.plan, "watchers", []) or []),
            run_id=str(self.control.run_id or ""),
            enabled=self.runtime_global_watcher_enabled,
            max_watchers=int(self.global_watcher_scheduler_max_watchers or 64),
            max_jump_requests=int(self.global_watcher_scheduler_max_jump_requests or 32),
            history_limit=self.history_limit,
        )
        self.global_watcher_scheduler_error = ""
        if self.global_watcher_scheduler_enabled and not project_global_watcher_requested:
            self.global_watcher_scheduler_error = "GLOBAL_WATCHER_SCHEDULER_PROJECT_SETTING_REQUIRED"
        if self.runtime_global_watcher_enabled:
            if not list(getattr(self.plan, "watchers", []) or []):
                self.global_watcher_scheduler_error = "GLOBAL_WATCHER_SCHEDULER_NO_DEFINITIONS"
            for watcher in list(getattr(self.plan, "watchers", []) or []):
                if not bool(getattr(watcher, "enabled", True)):
                    continue
                watch_node = self.nodes.get(str(getattr(watcher, "watch_node", "") or ""))
                if watch_node is None:
                    self.global_watcher_scheduler_error = f"GLOBAL_WATCHER_SOURCE_NOT_FOUND: {getattr(watcher, 'watch_node', '')}"
                    break
                if str(getattr(watch_node, "op", "") or "") not in GLOBAL_WATCHER_ALLOWED_OPS:
                    self.global_watcher_scheduler_error = f"GLOBAL_WATCHER_SOURCE_OP_NOT_ALLOWED: {getattr(watch_node, 'op', '')}"
                    break
                action = str(getattr(watcher, "action", "publish_event") or "publish_event")
                if action not in {"publish_event", "jump", GLOBAL_WATCHER_HANDOFF_ACTION}:
                    self.global_watcher_scheduler_error = f"GLOBAL_WATCHER_ACTION_NOT_ALLOWED: {action}"
                    break
                if action == "jump" and not self.global_watcher_allow_jump:
                    self.global_watcher_scheduler_error = "GLOBAL_WATCHER_JUMP_NOT_AVAILABLE_IN_CANONICAL_RUN"
                    break
                if action == GLOBAL_WATCHER_HANDOFF_ACTION and not callable(getattr(self.watcher_probe_executor, "observe_global", None)):
                    self.global_watcher_scheduler_error = "GLOBAL_WATCHER_HANDOFF_SHARED_PROBE_REQUIRED"
                    break
                if action != GLOBAL_WATCHER_HANDOFF_ACTION and watcher.scope != "global":
                    self.global_watcher_scheduler_error = f"GLOBAL_WATCHER_SCOPE_NOT_GLOBAL: {getattr(watcher, 'scope', '')}"
                    break
                if action == "jump" and str(getattr(watcher, "target_node", "") or "") not in self.nodes:
                    self.global_watcher_scheduler_error = f"GLOBAL_WATCHER_JUMP_TARGET_NOT_FOUND: {getattr(watcher, 'target_node', '')}"
                    break

    def runtime_provenance_for_node(self, node_id: str) -> dict[str, str]:
        if not self.hierarchical_provenance_enabled:
            return {}
        key = str(node_id or "")
        cached = self.node_provenance_cache.get(key)
        if cached is not None:
            return dict(cached)
        resolved = {
            str(k): str(v)
            for k, v in self.plan.provenance_for_node(key).items()
            if v is not None
        }
        self.node_provenance_cache[key] = resolved
        return dict(resolved)

    def runtime_root_provenance(self) -> dict[str, str]:
        if not self.hierarchical_provenance_enabled:
            return {}
        return {
            str(key): str(value)
            for key, value in self.plan.root_provenance().items()
            if value is not None
        }

    def project_node_result_provenance(
        self,
        values: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        if not self.hierarchical_provenance_enabled:
            return values
        projected: dict[str, dict[str, Any]] = {}
        for key, raw in values.items():
            item = dict(raw) if isinstance(raw, dict) else raw
            if isinstance(item, dict) and not isinstance(item.get("provenance"), dict):
                provenance = self.runtime_provenance_for_node(str(key))
                if not provenance:
                    source_node_id = str(
                        item.get("source_node", item.get("node_id", item.get("source_node_id", "")))
                        or ""
                    )
                    provenance = self.runtime_provenance_for_node(source_node_id)
                if provenance:
                    item["provenance"] = provenance
            projected[str(key)] = item
        return projected

    def probe_with_health(self, node: RuntimeNode, runtime_plan: RuntimePlan) -> RuntimeProbeResult:
        result = self.probe_executor(node, runtime_plan)
        if result.recognition_result:
            self.recognition_flight_recorder.record(
                node.id, node.op, self.visited.total, result.recognition_result, result.detail, result.frame,
            )
        return result

    def runner_owned_now_ms(self, runtime_node: RuntimeNode) -> tuple[int, str]:
        """Resolve one monotonic decision timestamp for a Runtime op.

        ``now_ms=0`` is the normal product contract and means the unique Runner
        injects its monotonic clock.  Positive authored values remain as a
        deterministic legacy fixture override so historical tests and saved
        blueprints keep their exact behavior while production time actually
        advances.
        """

        configured = int(runtime_node.params.get("now_ms", 0) or 0)
        if configured > 0:
            return configured, "legacy_explicit_fixture_override"
        resolved = int(float(self.runner_decision_clock_ms()))
        if resolved < 0:
            raise ValueError("runner decision clock returned a negative monotonic time")
        return resolved, "runner_owned_monotonic_clock"

    def canonical_action_provenance(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        # Pin the Runner-observed pre-state on this exact action receipt. A saved
        # graph may legitimately bind verification to its post-action barrier.
        metadata = receipt.get("metadata", {})
        target = metadata.get("action_target", {}) if isinstance(metadata, Mapping) else {}
        target_meta = target.get("metadata", {}) if isinstance(target, Mapping) else {}
        expected_frame = str(target_meta.get("frame_id", ""))
        identity = frame_identity_from_action_receipt(receipt)
        baseline, baseline_index = {}, -1
        for source_node, candidate in self.scene_source_last_success_by_node.items():
            if (not expected_frame or (str(candidate.get("frame_id", "")) == expected_frame
                    and frame_identity_from_scene_state(candidate) == identity)):
                index = self.observation_trace_positions.get(source_node, -1)
                if index > baseline_index:
                    baseline, baseline_index = candidate, index
        return {"run_id": str(self.control.run_id), "node_id": self.current,
            "action_id": f"{self.current}:{self.trace.total}", "trace_index": self.trace.total,
            "before_scene_state": deepcopy(baseline), "before_trace_index": baseline_index}

    def record_controller_task_result(self, task_key: str, record: Mapping[str, Any]) -> None:
        key = str(task_key)
        is_new = key not in self.controller_task_results
        self.controller_task_results[key] = dict(record)
        if is_new:
            self.controller_task_results_total += 1
        if self.history_limit is not None and len(self.controller_task_results) > self.history_limit:
            oldest_key = next(iter(self.controller_task_results))
            del self.controller_task_results[oldest_key]
            self.controller_task_results_omitted += 1

    def emit_runtime_event(
        self,
        event: str,
        *,
        node_id: str = "",
        detail: str = "",
        state: str = "",
        **extra: Any,
    ) -> None:
        interaction_diagnostics.runner_event(event, self.control.run_id, node_id, state or self.control.state)
        if self.execution_evidence_sink is not None and event in self.durable_evidence_events:
            # Durable receipt capture precedes further execution. Do not put it
            # in the best-effort projection try/except below.
            self.execution_evidence_sink({
                "event": event, "run_id": self.control.run_id, "node_id": node_id,
                "tick_index": self.control.tick_index, "state": state or self.control.state,
                "provenance": self.runtime_provenance_for_node(node_id), **extra,
            })
        audit_selected = False
        if self.runtime_audit_event_callback is not None:
            try:
                audit_selected = (
                    self.runtime_audit_event_filter is None
                    or bool(self.runtime_audit_event_filter(str(event or "")))
                )
            except Exception:
                # Read-only audit filtering must never affect execution.
                audit_selected = False
        if self.runtime_event_callback is None and not audit_selected:
            return
        try:
            payload = {
                "schema_version": "runtime_event_v0_1",
                "event": str(event or ""),
                "node_id": str(node_id or ""),
                "detail": str(detail or ""),
                "state": str(state or self.control.state or ""),
                "run_id": str(self.control.run_id or ""),
                "tick_index": int(getattr(self.control, "tick_index", 0) or 0),
            }
            provenance = (
                self.runtime_provenance_for_node(str(node_id or ""))
                if str(node_id or "")
                else self.runtime_root_provenance()
            )
            if provenance:
                payload["provenance"] = dict(provenance)
                for key in (
                    "root_document_id",
                    "instance_path",
                    "definition_document_id",
                    "source_node_id",
                    "source_port_id",
                    "source_edge_id",
                ):
                    payload[key] = str(provenance.get(key, "") or "")
            payload.update({str(key): value for key, value in extra.items()})
            if event in {"node_enter", "node_exit"}:
                payload["task_progress"] = self.task_progress.live(node_id, self.recognition_flight_recorder.latest)
            if audit_selected and self.runtime_audit_event_callback is not None:
                try:
                    self.runtime_audit_event_callback(payload)
                except Exception:
                    # Product audit projection is read-only and non-authoritative.
                    pass
            if self.runtime_event_callback is not None:
                try:
                    self.runtime_event_callback(
                        dict(payload) if audit_selected else payload
                    )
                except Exception:
                    # Detailed/UI diagnostics must never break the runner.
                    pass
        except Exception:
            # Runtime event projection must never break the runner.
            pass

    def invoke_controller_task_executor(
        self,
        *,
        task_node: RuntimeNode,
        event_callback: ControllerTaskEventCallback,
        task_cancellation: ControllerTaskCancellationToken | None = None,
    ) -> RuntimeControllerTaskResult:
        if self.controller_task_executor is None:
            raise RuntimeError("CONTROLLER_TASK_EXECUTOR_REQUIRED")
        kwargs: dict[str, Any] = {
            "node": task_node,
            "plan": self.plan,
            "run_control": self.control,
            "event_callback": event_callback,
        }
        if task_cancellation is not None:
            try:
                signature = inspect.signature(self.controller_task_executor)
                accepts_token = (
                    "task_cancellation" in signature.parameters
                    or any(
                        parameter.kind == inspect.Parameter.VAR_KEYWORD
                        for parameter in signature.parameters.values()
                    )
                )
            except (TypeError, ValueError):
                accepts_token = False
            if not accepts_token:
                raise TypeError("CONTROLLER_TASK_EXECUTOR_DOES_NOT_SUPPORT_COOPERATIVE_CANCELLATION")
            kwargs["task_cancellation"] = task_cancellation
        return normalize_controller_task_result(self.controller_task_executor(**kwargs))

    def record_orchestrator_observation(self, node_obj: RuntimeNode | None, obs: Mapping[str, Any] | None) -> None:
        if not isinstance(obs, Mapping) or not obs:
            return
        if obs.get("frame_id") or obs.get("captured_at_monotonic") or obs.get("observed_at_ms"):
            self.latest_fresh_observation = deepcopy(dict(obs))
        if self.active_handoff_episode is not None and node_obj is not None:
            copied = deepcopy(dict(obs))
            self.active_handoff_episode["child_observations"][str(node_obj.id)] = copied
            source_id = str((node_obj.provenance or {}).get("source_node_id", "") or "")
            if source_id:
                self.active_handoff_episode["child_observations"][source_id] = copied

    def record_input_result(self, node_id: str, result: dict[str, Any]) -> None:
        self.input_results[node_id] = dict(result)
        if self.track_task_progress:
            self.task_progress.record_action(result.get("canonical_action"))
        metadata = result.get("metadata") if isinstance(result.get("metadata"), Mapping) else {}
        lifecycle_snap = output_dispatch_lifecycle_snapshot(metadata)
        not_issued = bool(
            metadata.get("input_issued") is False
            or metadata.get("input_not_issued") is True
            or metadata.get("input_issue_state") == "NOT_ISSUED"
            or lifecycle_snap.get("phase") == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE
            or lifecycle_snap.get("lifecycle_phase") == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE
        )
        now_mono = float(self.observation_monotonic())
        issued_at = float(lifecycle_snap.get("issued_at_monotonic") or 0.0) or now_mono
        completed_at = float(lifecycle_snap.get("completed_at_monotonic") or 0.0) or now_mono
        is_real = result.get("dry_run") is False
        if not not_issued and result.get("ok") is True:
            if self.active_handoff_episode is not None:
                self.active_handoff_episode["child_input_count"] += 1
                if self.active_handoff_episode["first_child_action_monotonic"] <= 0.0:
                    self.active_handoff_episode["first_child_action_monotonic"] = issued_at
                self.active_handoff_episode["last_child_action_completed_monotonic"] = max(
                    self.active_handoff_episode["last_child_action_completed_monotonic"], completed_at
                )
                self.active_handoff_episode["real_input"] = bool(self.active_handoff_episode["real_input"] or is_real)
            elif self.active_stage_cycle is not None:
                self.active_stage_cycle["issued_input_count"] += 1
                if self.active_stage_cycle["first_action_monotonic"] <= 0.0:
                    self.active_stage_cycle["first_action_monotonic"] = issued_at
                self.active_stage_cycle["last_action_completed_monotonic"] = max(
                    self.active_stage_cycle["last_action_completed_monotonic"], completed_at
                )
                self.active_stage_cycle["real_input"] = bool(self.active_stage_cycle["real_input"] or is_real)
            elif self.active_intent_cycle is not None and is_real:
                self.active_intent_cycle["issued_input_count"] += 1
                if self.active_intent_cycle["first_action_monotonic"] <= 0.0:
                    self.active_intent_cycle["first_action_monotonic"] = issued_at
                self.active_intent_cycle["last_action_completed_monotonic"] = max(
                    self.active_intent_cycle["last_action_completed_monotonic"], completed_at
                )
                self.active_intent_cycle["real_input"] = True
        elif (
            not not_issued
            and result.get("ok") is not True
            and is_real
            and self.active_handoff_episode is None
            and self.active_stage_cycle is None
            and self.active_intent_cycle is not None
        ):
            self.active_intent_cycle["issued_input_count"] += 1
            if self.active_intent_cycle["first_action_monotonic"] <= 0.0:
                self.active_intent_cycle["first_action_monotonic"] = issued_at
            self.active_intent_cycle["last_action_completed_monotonic"] = max(
                self.active_intent_cycle["last_action_completed_monotonic"], completed_at
            )
            self.active_intent_cycle["real_input"] = True
            self.active_intent_cycle["input_clean"] = False
        if self.continuous and self.execution_evidence_sink is not None and result.get("dry_run") is False:
            self.execution_evidence_sink({
                "event": "input_execution_recorded", "run_id": self.control.run_id,
                "node_id": node_id, "tick_index": self.control.tick_index, "state": str(self.control.state),
                "provenance": self.runtime_provenance_for_node(node_id), "input_result": result,
            })

    def control_interrupt_result(self, node_id: str, where: str) -> _Stop | None:
        interrupt = self.control.checkpoint(node_id=node_id, detail=where)
        if not interrupt:
            return None
        detail = f"run_control {interrupt} at {where}"
        self.logs.append(f"[RUN_CONTROL] {detail} run_id={self.control.run_id}")
        self.trace.append(RuntimeTraceEvent(node_id, "run_control", interrupt, detail))
        return _Stop(False, detail)
