from __future__ import annotations

"""Resident-owned replaceable Brain lifecycle integration.

V4.445.0 productized the sealed BE/EC lifecycle inside the normal Resident product
lifetime. V4.447.0 added the minimal read-only EC2 body package. V4.447.1 adds only
the explicitly configured controlled workspace edit + registered build/test slice.
V4.448.0 additionally projects product-owned temporal-wake continuity events through
the existing startup-context read surface; due events never auto-resume old work.
V4.449.0 adds only a product-owned fresh wake re-entry handoff: after current provider/
permission/target/environment/evidence revalidation, this same lifecycle may create a
brand-new bounded BE4 session carrying the durable wake intent and unknown-effect flag.
Its side effects are forced through Saved Blueprint v2 -> compiler -> RuntimePlan ->
the unique Runner and a bounded host service. This service is *not* a second Runtime,
Runner, EditRunner, BuildRunner, shell, action scheduler or generic tool runtime.

    current Resident context -> BE1 -> BE2 -> BE3 -> BE4
      -> EC1 observation OR product-owned EC2 capability OR sealed Player-2 action handoff -> next turn
"""

from dataclasses import dataclass, replace
from copy import deepcopy
import json
from hashlib import sha256
from pathlib import Path
import threading
import time
from typing import Any, Mapping

from automation_studio.brain_active_perception import (
    BrainActivePerceptionCoordinator,
    BrainObservationCapabilityBinding,
    BRAIN_OBSERVATION_RESULT_SCHEMA,
    make_resident_cognition_observation_owner,
)
from automation_studio.brain_context_projection import (
    brain_source_fact_from_named_context,
    brain_source_facts_from_resident_context,
    brain_source_facts_from_strategy_memory_snapshot,
    brain_source_facts_from_user_memory_snapshot,
    brain_source_facts_from_capability_result,
    brain_source_fact_from_task_plan,
    create_brain_context_source_fact,
    project_brain_context,
    BrainContextProjectionPolicy,
)
from automation_studio.brain_intent_admission_routing import (
    BrainIntentAdmissionRouter,
    BrainIntentAdmissionScope,
)
from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryQuery
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskPolicy, TERMINAL_STATES
from automation_studio.brain_episodic_self_model import (
    BrainMemoryReviewOwner,
    BrainTaskEpisodeStore,
)
from automation_studio.self_knowledge import SelfKnowledgeStore
from automation_studio.user_memory import DEFAULT_USER_SCOPE_ID, UserMemoryStore
from automation_studio.resident_brain_interaction import ResidentBrainInteractionService
from automation_studio.brain_tool_workspace_capability import BrainToolWorkspaceCapabilityBus
from automation_studio.resident_brain_minimal_body import ResidentBrainMinimalBodyService
from automation_studio.player2_resident_action_handoff import (
    STATUS_PLAYER2_ACTION_INCOMPLETE,
    Player2ResidentActionHandoffService,
)
from automation_studio.resident_brain_controlled_workspace import (
    ResidentBrainControlledWorkspaceConfig,
    ResidentBrainControlledWorkspaceService,
)


RESIDENT_BRAIN_LIFECYCLE_SCHEMA = "resident_brain_lifecycle_v0_1"
RESIDENT_BRAIN_LIFECYCLE_CONFIG_SCHEMA = "resident_brain_lifecycle_config_v0_1"
RESIDENT_BRAIN_LIFECYCLE_CONTRACT = (
    "normal_resident_product_owned_replaceable_brain_lifecycle_one_bounded_be4_session_"
    "be1_context_be2_exact_provider_be3_local_admission_ec1_existing_resident_observation_owner_"
    "result_returns_to_same_session_next_brain_turn_explicit_shutdown_cancel_no_second_runtime_runner_"
    "input_memory_network_scheduler_or_validation_owned_lifetime_readonly_ec2_minimal_body_plus_"
    "configured_controlled_workspace_side_effects_plus_temporal_wake_startup_context_and_fresh_reentry_plus_"
    "explicit_player2_action_handoff_plus_oc2_product_interaction_consumption_plus_oc3_existing_memory_"
    "authority_review_and_be1_projection_v0_8"
)

DEFAULT_CONFIG_RELATIVE_PATH = Path("config") / "resident_brain_lifecycle.json"
DEFAULT_GOAL_REF = "goal:resident-brain:embodiment-readiness"
DEFAULT_GOAL_SUMMARY = (
    "Maintain one bounded Resident-owned cognitive task, obtain one fresh local environment "
    "observation when needed, inspect the returned evidence, then complete without bypassing "
    "the canonical Koyori body."
)
DEFAULT_OBSERVATION_BINDING_ID = "resident.observation.current_environment"
DEFAULT_OBSERVATION_CAPABILITY_REF = "resident.capability.current_environment_observation"
DEFAULT_OBSERVATION_OWNER_ID = "resident.perception.cognition_evidence"
DEFAULT_OBSERVATION_TARGET_REF = "resident.current_environment"

LIFECYCLE_DISABLED = "DISABLED"
LIFECYCLE_READY = "READY"
LIFECYCLE_RUNNING = "RUNNING"
LIFECYCLE_COMPLETED = "COMPLETED"
LIFECYCLE_PAUSED = "PAUSED"
LIFECYCLE_CANCELLED = "CANCELLED"
LIFECYCLE_FAILED = "FAILED"
LIFECYCLE_STOPPED = "STOPPED"
LIFECYCLE_TERMINAL = frozenset(
    {LIFECYCLE_DISABLED, LIFECYCLE_COMPLETED, LIFECYCLE_PAUSED, LIFECYCLE_CANCELLED, LIFECYCLE_FAILED, LIFECYCLE_STOPPED}
)


class ResidentBrainLifecycleError(ValueError):
    pass


def _bounded_text(value: Any, *, field: str, allow_empty: bool = False, limit: int = 4096) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit:
        raise ResidentBrainLifecycleError(f"RESIDENT_BRAIN_{field.upper()}_INVALID")
    return text


def _bounded_int(value: Any, *, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise ResidentBrainLifecycleError(f"RESIDENT_BRAIN_{field.upper()}_INVALID")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ResidentBrainLifecycleError(f"RESIDENT_BRAIN_{field.upper()}_INVALID") from exc
    if not minimum <= number <= maximum:
        raise ResidentBrainLifecycleError(f"RESIDENT_BRAIN_{field.upper()}_INVALID")
    return number


@dataclass(frozen=True, slots=True)
class ResidentBrainLifecycleConfig:
    enabled: bool = False
    provider_registry_path: str = ""
    provider_id: str = ""
    model_id: str = ""
    provider_timeout_ms: int = 10_000
    max_turns: int = 4
    max_elapsed_ms: int = 60_000
    turn_ttl_ms: int = 30_000
    observation_deadline_ms: int = 10_000
    controlled_workspace_config_path: str = ""
    goal_ref: str = DEFAULT_GOAL_REF
    goal_summary: str = DEFAULT_GOAL_SUMMARY
    schema: str = RESIDENT_BRAIN_LIFECYCLE_CONFIG_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != RESIDENT_BRAIN_LIFECYCLE_CONFIG_SCHEMA:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONFIG_SCHEMA_INVALID")
        _bounded_int(self.provider_timeout_ms, field="provider_timeout_ms", minimum=100, maximum=120_000)
        _bounded_int(self.max_turns, field="max_turns", minimum=2, maximum=64)
        _bounded_int(self.max_elapsed_ms, field="max_elapsed_ms", minimum=1_000, maximum=4 * 60 * 60 * 1000)
        _bounded_int(self.turn_ttl_ms, field="turn_ttl_ms", minimum=1_000, maximum=10 * 60 * 1000)
        _bounded_int(self.observation_deadline_ms, field="observation_deadline_ms", minimum=100, maximum=120_000)
        _bounded_text(self.goal_ref, field="goal_ref", limit=512)
        _bounded_text(self.goal_summary, field="goal_summary", limit=4000)
        if self.enabled:
            _bounded_text(self.provider_registry_path, field="provider_registry_path", limit=4096)
            _bounded_text(self.provider_id, field="provider_id", limit=512)
            _bounded_text(self.model_id, field="model_id", limit=512)

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "ResidentBrainLifecycleConfig":
        allowed = {
            "schema",
            "enabled",
            "provider_registry_path",
            "provider_id",
            "model_id",
            "provider_timeout_ms",
            "max_turns",
            "max_elapsed_ms",
            "turn_ttl_ms",
            "observation_deadline_ms",
            "controlled_workspace_config_path",
            "goal_ref",
            "goal_summary",
        }
        extra = sorted(str(key) for key in set(payload) - allowed)
        if extra:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONFIG_ADDITIONAL_FIELD:" + ",".join(extra))
        enabled = payload.get("enabled", False)
        if not isinstance(enabled, bool):
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_ENABLED_INVALID")
        return cls(
            schema=str(payload.get("schema", RESIDENT_BRAIN_LIFECYCLE_CONFIG_SCHEMA) or ""),
            enabled=enabled,
            provider_registry_path=str(payload.get("provider_registry_path", "") or ""),
            provider_id=str(payload.get("provider_id", "") or ""),
            model_id=str(payload.get("model_id", "") or ""),
            provider_timeout_ms=int(payload.get("provider_timeout_ms", 10_000) or 10_000),
            max_turns=int(payload.get("max_turns", 4) or 4),
            max_elapsed_ms=int(payload.get("max_elapsed_ms", 60_000) or 60_000),
            turn_ttl_ms=int(payload.get("turn_ttl_ms", 30_000) or 30_000),
            observation_deadline_ms=int(payload.get("observation_deadline_ms", 10_000) or 10_000),
            controlled_workspace_config_path=str(payload.get("controlled_workspace_config_path", "") or ""),
            goal_ref=str(payload.get("goal_ref", DEFAULT_GOAL_REF) or DEFAULT_GOAL_REF),
            goal_summary=str(payload.get("goal_summary", DEFAULT_GOAL_SUMMARY) or DEFAULT_GOAL_SUMMARY),
        )

    @classmethod
    def from_file(cls, path: str | Path) -> "ResidentBrainLifecycleConfig":
        resolved = Path(path).expanduser().resolve(strict=False)
        try:
            payload = json.loads(resolved.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        except Exception as exc:
            raise ResidentBrainLifecycleError(
                f"RESIDENT_BRAIN_CONFIG_READ_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        if not isinstance(payload, Mapping):
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONFIG_OBJECT_REQUIRED")
        return cls.from_mapping(payload)

    def resolve_registry_path(self, project_root: Path) -> Path:
        raw = Path(self.provider_registry_path).expanduser()
        if not raw.is_absolute():
            raw = project_root / raw
        return raw.resolve(strict=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "enabled": self.enabled,
            "provider_registry_path": self.provider_registry_path,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "provider_timeout_ms": self.provider_timeout_ms,
            "max_turns": self.max_turns,
            "max_elapsed_ms": self.max_elapsed_ms,
            "turn_ttl_ms": self.turn_ttl_ms,
            "observation_deadline_ms": self.observation_deadline_ms,
            "controlled_workspace_config_path": self.controlled_workspace_config_path,
            "goal_ref": self.goal_ref,
            "goal_summary": self.goal_summary,
            "product_owned": True,
            "provider_mutable": False,
        }


class ResidentBrainLifecycleService:
    """One explicit cognitive lifecycle owned by ``ResidentProductProcess``.

    The worker advances BE/EC cognitive coordination and may hand an already-admitted
    PROPOSE_ACTION to the sealed Player-2 product boundary.  It never creates a
    RuntimePlan or calls Runner/InputService directly; canonical action execution
    remains owned by the existing P2S4/P2S3/P2S0 -> BE5 product chain.
    """

    def __init__(
        self,
        *,
        config: ResidentBrainLifecycleConfig,
        project_root: str | Path,
        context_service: Any,
        visual_context_service: Any,
        resident_host: Any | None = None,
        foreground_context_service: Any | None = None,
        temporal_wake_supplier: Any | None = None,
        device_health_supplier: Any | None = None,
        body_proprioception_supplier: Any | None = None,
        player2_action_handoff: Player2ResidentActionHandoffService | None = None,
        strategy_memory_snapshot_supplier: Any | None = None,
        user_memory_store: UserMemoryStore | None = None,
        task_episode_store: BrainTaskEpisodeStore | None = None,
        self_knowledge_store: SelfKnowledgeStore | None = None,
        project_home_store: Any | None = None,
        now_ms: Any | None = None,
    ) -> None:
        self._config = config
        self._project_root = Path(project_root).expanduser().resolve(strict=False)
        self._context_service = context_service
        self._project_home_store = project_home_store
        self._visual_context_service = visual_context_service
        self._resident_host = resident_host
        self._foreground_context_service = foreground_context_service
        self._temporal_wake_supplier = temporal_wake_supplier
        self._device_health_supplier = device_health_supplier
        self._body_proprioception_supplier = body_proprioception_supplier
        self._player2_action_handoff = player2_action_handoff
        self._strategy_memory_snapshot_supplier = strategy_memory_snapshot_supplier
        self._user_memory_store = user_memory_store or UserMemoryStore()
        self._task_episode_store = task_episode_store or BrainTaskEpisodeStore()
        self._self_knowledge_store = self_knowledge_store or SelfKnowledgeStore()
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._kernel = BrainTaskKernel()
        from automation_studio.brain_intent_admission_routing import BrainIntentRoutePolicy
        self._router = BrainIntentAdmissionRouter(BrainIntentRoutePolicy() if config.enabled else
            BrainIntentRoutePolicy(allowed_intent_kinds=("RESPOND", "ASK_USER", "REQUEST_OBSERVATION", "PROPOSE_ACTION", "SELECT_SKILL", "WAIT", "CANCEL", "COMPLETE")))
        self._provider_host: BrainProviderHost | None = None
        self._observation: BrainActivePerceptionCoordinator | None = None
        self._tool_bus: BrainToolWorkspaceCapabilityBus | None = None
        self._minimal_body: ResidentBrainMinimalBodyService | None = None
        self._controlled_workspace: ResidentBrainControlledWorkspaceService | None = None
        self._interaction: ResidentBrainInteractionService | None = None
        self._session_id = ""
        self._state = LIFECYCLE_DISABLED if not config.enabled else LIFECYCLE_READY
        self._last_error = ""
        self._last_provider_status = ""
        self._last_provider_response: dict[str, Any] = {}
        self._last_route_intent = ""
        # RTU1R observability only: these bounded counters prove which identity
        # surface a real replaceable Brain actually used.  They do not participate
        # in admission, routing, freshness, retries, or execution authority.
        self._request_reasoning_candidate_count = 0
        self._request_reasoning_capability_handle_count = 0
        self._request_reasoning_legacy_identity_count = 0
        self._admitted_capability_handle_mediation_count = 0
        self._last_observation_result: dict[str, Any] = {}
        self._last_player2_action_result: dict[str, Any] = {}
        self._last_player2_action_fact: Any | None = None
        self._turn_ids: list[str] = []
        self._turn_session_ids: list[str] = []
        self._started_at_ms = 0
        self._finished_at_ms = 0
        self._observation_count = 0
        self._active_goal_ref = config.goal_ref
        self._active_goal_summary = config.goal_summary
        self._wake_reentry_context: dict[str, Any] = {}
        self._wake_reentry_session = False
        self._retired_session_count = 0
        self._last_retired_session: dict[str, Any] = {}
        self._proposal: dict[str, Any] = {}

        if not config.enabled:
            return

        self._ensure_provider_host()
        if self._provider_host.resolve(config.provider_id, config.model_id) is None:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_PROVIDER_IDENTITY_NOT_REGISTERED")
        self._ensure_observation_owner()

        def _safe_call(target: Any, method_name: str, default: Mapping[str, Any]) -> Mapping[str, Any]:
            method = getattr(target, method_name, None) if target is not None else None
            if not callable(method):
                return dict(default)
            try:
                value = method()
            except TypeError:
                value = method(refresh=False)
            except Exception:
                return dict(default)
            if hasattr(value, "to_dict") and callable(value.to_dict):
                value = value.to_dict()
            return dict(value or {}) if isinstance(value, Mapping) else dict(default)

        controlled_config_path = str(config.controlled_workspace_config_path or "").strip()
        controlled_config = ResidentBrainControlledWorkspaceConfig()
        if controlled_config_path:
            controlled_path = Path(controlled_config_path).expanduser()
            if not controlled_path.is_absolute():
                controlled_path = self._project_root / controlled_path
            controlled_config = ResidentBrainControlledWorkspaceConfig.from_file(controlled_path)
        self._controlled_workspace = ResidentBrainControlledWorkspaceService(
            config=controlled_config,
            project_root=self._project_root,
            source_authority=None,
            now_ms=self._now_ms,
        )

        self._minimal_body = ResidentBrainMinimalBodyService(
            project_root=self._project_root,
            host_health_supplier=lambda: _safe_call(self._resident_host, "health", {}),
            foreground_supplier=lambda: _safe_call(self._foreground_context_service, "snapshot", {"available": False}),
            visual_health_supplier=lambda: _safe_call(self._visual_context_service, "health", {}),
            context_health_supplier=lambda: _safe_call(self._context_service, "health", {}),
            unresolved_current_supplier=lambda: _safe_call(self._resident_host, "unresolved_work_snapshot", {"available": False, "records": []}),
            unresolved_startup_supplier=lambda: _safe_call(self._resident_host, "unresolved_work_startup_snapshot", {"available": False, "records": []}),
            temporal_wake_supplier=(
                (lambda: _safe_call(self._temporal_wake_supplier, "snapshot", {"available": False, "events": []}))
                if self._temporal_wake_supplier is not None
                else None
            ),
            device_health_supplier=(
                (lambda: _safe_call(self._device_health_supplier, "brain_projection", {"state": "UNKNOWN", "fresh": False, "reason_codes": ["DEVICE_HEALTH_UNAVAILABLE"]}))
                if self._device_health_supplier is not None
                else None
            ),
            additional_source_roots=self._controlled_workspace.readonly_source_roots(),
            body_proprioception_supplier=self._body_proprioception_supplier,
            now_ms=self._now_ms,
        )
        self._controlled_workspace.attach_source_authority(self._minimal_body)
        body_bindings = self._minimal_body.bindings()
        body_owners = dict(self._minimal_body.owners())
        if self._controlled_workspace.enabled:
            body_bindings = body_bindings + self._controlled_workspace.bindings()
            body_owners.update(self._controlled_workspace.owners())
        self._tool_bus = BrainToolWorkspaceCapabilityBus(
            self._kernel,
            body_bindings,
            body_owners,
        )
        self._minimal_body.attach_tool_bus(self._tool_bus)

        memory_review_owner = BrainMemoryReviewOwner(
            self._kernel,
            self._task_episode_store,
            self._self_knowledge_store,
        )
        self._interaction = ResidentBrainInteractionService(
            self._kernel,
            memory_review_owner=memory_review_owner,
            user_memory_store=self._user_memory_store,
            task_episode_store=self._task_episode_store,
            now_ms=self._now_ms,
        )

    @classmethod
    def from_config_path(
        cls,
        *,
        config_path: str | Path | None,
        project_root: str | Path,
        context_service: Any,
        visual_context_service: Any,
        resident_host: Any | None = None,
        foreground_context_service: Any | None = None,
        temporal_wake_supplier: Any | None = None,
        device_health_supplier: Any | None = None,
        body_proprioception_supplier: Any | None = None,
        player2_action_handoff: Player2ResidentActionHandoffService | None = None,
        strategy_memory_snapshot_supplier: Any | None = None,
        user_memory_store: UserMemoryStore | None = None,
        task_episode_store: BrainTaskEpisodeStore | None = None,
        self_knowledge_store: SelfKnowledgeStore | None = None,
        project_home_store: Any | None = None,
        now_ms: Any | None = None,
    ) -> "ResidentBrainLifecycleService":
        root = Path(project_root).expanduser().resolve(strict=False)
        path = Path(config_path).expanduser() if config_path is not None else (root / DEFAULT_CONFIG_RELATIVE_PATH)
        if not path.is_absolute():
            path = root / path
        return cls(
            config=ResidentBrainLifecycleConfig.from_file(path),
            project_root=root,
            context_service=context_service,
            visual_context_service=visual_context_service,
            resident_host=resident_host,
            foreground_context_service=foreground_context_service,
            temporal_wake_supplier=temporal_wake_supplier,
            device_health_supplier=device_health_supplier,
            body_proprioception_supplier=body_proprioception_supplier,
            player2_action_handoff=player2_action_handoff,
            strategy_memory_snapshot_supplier=strategy_memory_snapshot_supplier,
            user_memory_store=user_memory_store,
            task_episode_store=task_episode_store,
            self_knowledge_store=self_knowledge_store,
            project_home_store=project_home_store,
            now_ms=now_ms,
        )

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled)

    @property
    def session_id(self) -> str:
        with self._lock:
            return self._session_id

    def _projection(self, *, preserved_facts: tuple[Any, ...] = ()):
        now = int(self._now_ms())
        facts: list[Any] = []
        current = self._context_service.current(refresh_observation=False)
        facts.extend(brain_source_facts_from_resident_context(current, now_ms=now))
        plan_fact = self._project_task_plan_fact()
        if plan_fact is not None:
            facts.append(plan_fact)

        # OC3 consumes only detached snapshots from the existing memory authorities.
        # These reads add context facts; they do not grant the replaceable Brain any
        # repository, CAS, review or mutation handle.
        user_memory_snapshot = self._user_memory_store.snapshot(
            user_scope_id=DEFAULT_USER_SCOPE_ID
        )
        facts.extend(
            brain_source_facts_from_user_memory_snapshot(
                user_memory_snapshot,
                now_ms=now,
            )
        )
        task_episode_query = self._task_episode_store.query(limit=8)
        facts.extend(task_episode_query.to_be1_source_facts(now_ms=now))
        if self._strategy_memory_snapshot_supplier is not None:
            strategy_snapshot = self._strategy_memory_snapshot_supplier()
            if strategy_snapshot is not None:
                facts.extend(
                    brain_source_facts_from_strategy_memory_snapshot(
                        strategy_snapshot,
                        now_ms=now,
                    )
                )
        facts.append(
            brain_source_fact_from_named_context(
                kind="SELF_CONTEXT",
                ref="resident.self.koyori",
                value={
                    "identity_ref": "resident.self.koyori",
                    "product": "Koyori",
                    "lifecycle_owner": "ResidentProductProcess",
                    "brain_session_id": self._session_id,
                    "provider_id": self._config.provider_id,
                    "model_id": self._config.model_id,
                    "wake_reentry_session": bool(self._wake_reentry_session),
                },
                summary="Koyori Resident owns this replaceable Brain session and its current provider identity.",
                now_ms=now,
                priority=60,
            )
        )
        facts.append(
            create_brain_context_source_fact(
                kind="SELF_CONTEXT",
                ref="resident.brain.current-route-surface",
                source_schema="resident_brain_current_route_surface_v0_1",
                payload={
                    "consumable_intents": [
                        "RESPOND",
                        "ASK_USER",
                        "PROPOSE_MEMORY",
                        "REQUEST_OBSERVATION",
                        "REQUEST_REASONING",
                        *(["PROPOSE_ACTION"] if self._player2_action_handoff is not None else []),
                        "WAIT",
                        "CANCEL",
                        "COMPLETE",
                    ],
                    "currently_unconsumed_intents": [
                        "REQUEST_HONEYCOMB_DELIBERATION",
                        *([] if self._player2_action_handoff is not None else ["PROPOSE_ACTION"]),
                    ],
                    "request_reasoning_uses_product_capability_catalog": True,
                    "request_reasoning_identity_surface": "capability_handle",
                    "typed_arguments_source": "intent.arguments",
                    "capability_binding_identity_owned_by_product": True,
                    "grounding_provenance_owned_by_product": True,
                    "unsupported_route_must_not_be_invented": True,
                },
                summary=(
                    "Current Resident lifecycle consumes RESPOND, ASK_USER, PROPOSE_MEMORY, "
                    + "REQUEST_OBSERVATION, REQUEST_REASONING, "
                    + ("PROPOSE_ACTION, " if self._player2_action_handoff is not None else "")
                    + "WAIT, CANCEL and COMPLETE. "
                    + "Use one product-issued capability_handle plus its argument_schema for REQUEST_REASONING; "
                    + "capability catalog search matches are already directly callable cards and do not require "
                    + "catalog expansion before use; Koyori owns binding and grounding; do not invent unsupported routes."
                ),
                observed_at_ms=now,
                freshness="NOT_APPLICABLE",
                priority=100,
                required=True,
                relevance_terms=("route", "intent", "capability", "arguments", "request_reasoning"),
            )
        )
        if self._wake_reentry_context:
            wake_payload = {
                "fresh_wake_reentry": True,
                "event_id": self._wake_reentry_context.get("event_id", ""),
                "task_ref": self._wake_reentry_context.get("task_ref", ""),
                "checkpoint_ref": self._wake_reentry_context.get("checkpoint_ref", ""),
                "last_verified_step": self._wake_reentry_context.get("last_verified_step", ""),
                "unknown_effect": bool(self._wake_reentry_context.get("unknown_effect", False)),
                "revalidation_digest": self._wake_reentry_context.get("revalidation_digest", ""),
                "fresh_request_required": True,
                "fresh_evidence_required": True,
                "stale_execution_tickets_invalidated": True,
                "old_request_resumed": False,
                "old_run_resumed": False,
                "unknown_effect_must_be_reassessed_before_retry": bool(
                    self._wake_reentry_context.get("unknown_effect_must_be_reassessed_before_retry", False)
                ),
            }
            facts.append(
                create_brain_context_source_fact(
                    kind="SELF_CONTEXT",
                    ref=f"resident.wake-reentry.{self._wake_reentry_context.get('event_id', 'current')}",
                    source_schema="resident_fresh_wake_reentry_context_v0_1",
                    payload=wake_payload,
                    summary=(
                        "Fresh temporal wake re-entry context. Reassess current evidence and any unknown effect before "
                        "deciding whether a new action request is appropriate; never replay the pre-wake request."
                    ),
                    observed_at_ms=now,
                    freshness="NOT_APPLICABLE",
                    priority=95,
                    required=True,
                    relevance_terms=("wake", "reentry", "fresh", "revalidation", "unknown_effect", "retry"),
                )
            )
        if self._observation is not None:
            facts.extend(self._observation.available_capability_source_facts(now_ms=now))
            if self._session_id:
                facts.extend(self._observation.recent_observation_source_facts(self._session_id))
        if self._tool_bus is not None:
            if self._session_id:
                # V4.455 session fact shelf: read-only projection reconstructed from
                # the authoritative body/workspace issuance ledgers.  It survives BE1
                # result compression without becoming a second mutable truth store.
                fact_records: list[dict[str, Any]] = []
                if self._minimal_body is not None:
                    fact_records.extend(self._minimal_body.session_fact_records(self._session_id))
                if self._controlled_workspace is not None and self._controlled_workspace.enabled:
                    fact_records.extend(self._controlled_workspace.session_fact_records(self._session_id))
                if fact_records:
                    fact_records.sort(
                        key=lambda row: (
                            str(row.get("fact_kind", "")),
                            str(row.get("subject_ref", "")),
                            -int(row.get("issued_at_ms", 0) or 0),
                        )
                    )
                    compact: list[dict[str, Any]] = []
                    seen_bundle: set[str] = set()
                    for row in fact_records:
                        bundle = str(row.get("bundle_id", "") or "")
                        if bundle and bundle in seen_bundle:
                            continue
                        if bundle:
                            seen_bundle.add(bundle)
                        compact.append(dict(row))
                        if len(compact) >= 64:
                            break
                    facts.append(
                        create_brain_context_source_fact(
                            kind="SELF_CONTEXT",
                            ref="resident.brain.session-fact-shelf",
                            source_schema="resident_brain_session_fact_shelf_v0_1",
                            payload={
                                "schema": "resident_brain_session_fact_shelf_v0_1",
                                "session_id": self._session_id,
                                "fact_count": len(compact),
                                "facts": compact,
                                "read_only_projection": True,
                                "authoritative_owners_remain_final": True,
                                "context_retention_is_not_fact_authority": True,
                                "backend_auto_planning": False,
                            },
                            summary=(
                                "Current same-session product-issued fact shelf reconstructed from authoritative owner ledgers. "
                                "Facts may unlock typed capability arguments; Koyori still revalidates issuance, freshness and effect semantics."
                            ),
                            observed_at_ms=now,
                            freshness="NOT_APPLICABLE",
                            priority=99,
                            required=True,
                            relevance_terms=("fact", "session", "prerequisite", "resource", "task", "log", "version"),
                        )
                    )
                # RTU1R progressive disclosure: a replaceable Brain begins with only
                # product-marked bootstrap capability cards (normally the capability
                # catalog search).  Non-bootstrap handles become visible only through
                # explicit product-owned catalog results retained in the session-local
                # result shelf.  This prevents an opaque handle from being selected
                # before its typed card was actually discovered and keeps capability
                # discovery separate from authority.
                facts.extend(
                    item
                    for item in self._tool_bus.available_capability_handle_source_facts(
                        session_id=self._session_id,
                        now_ms=now,
                    )
                    if item.required
                )
            if self._session_id:
                tool_results = list(self._tool_bus.recent_result_source_facts(self._session_id))
                if tool_results:
                    # A just-finished body operation must be visible to the very next
                    # Brain turn even when BE1's per-kind quota is saturated by older
                    # FRESH_EVIDENCE.  In RTU1R the most recent authoritative catalog
                    # discovery result is also a bounded session-local handle shelf:
                    # keep that one compact result visible until a newer catalog result
                    # replaces it, so a Brain can use a discovered opaque handle on a
                    # later turn without depending on incidental BE1 top-k cards.
                    # Neither requirement grants execution authority, changes freshness,
                    # nor re-timestamps any result.
                    latest = max(tool_results, key=lambda item: (item.observed_at_ms, item.ref))
                    catalog_results = [
                        item
                        for item in tool_results
                        if str(item.payload.get("output_schema", "") or "")
                        in {
                            "resident_body_capability_catalog_search_result_v0_1",
                            "resident_body_capability_catalog_expand_result_v0_1",
                        }
                    ]
                    latest_catalog = (
                        max(catalog_results, key=lambda item: (item.observed_at_ms, item.ref))
                        if catalog_results
                        else None
                    )
                    required_refs = {latest.ref}
                    if latest_catalog is not None:
                        required_refs.add(latest_catalog.ref)
                    tool_results = [
                        replace(item, required=(item.ref in required_refs or item.required))
                        for item in tool_results
                    ]
                facts.extend(tool_results)
        if self._session_id:
            if self._interaction is not None:
                facts.extend(self._interaction.source_facts(self._session_id))
            facts.extend(self._kernel.outstanding_work_source_facts(self._session_id, now_ms=now))
            # P2S5 carries forward only the exact sanitized RECENT_ACTION_RESULT
            # emitted by the sealed P2S0/BE5 action closure.  No runtime/binding/
            # path identity is reconstructed here and no result is re-timestamped.
            if self._last_player2_action_fact is not None:
                facts.append(self._last_player2_action_fact)
        facts.extend(preserved_facts)
        return project_brain_context(
            goal_ref=self._active_goal_ref,
            goal_summary=self._active_goal_summary,
            source_facts=tuple(facts),
            constraints=(
                "Use only product-admitted typed body capabilities.",
                "For REQUEST_REASONING select exactly one currently visible product-issued capability_handle and put only that card's typed fields in intent.arguments; undiscovered handles are unavailable. Capability-catalog search matches are directly callable and should be invoked by their returned handle rather than routed back through catalog expansion.",
                "For REQUEST_REASONING do not author capability_ref, binding_id, subject_ref, candidate_ref, evidence_refs, constraint_refs, owner, target, operation, profile, or grounding provenance; Koyori resolves and validates those internally.",
                "Choose only lifecycle-consumable intents advertised in resident.brain.current-route-surface.",
                "Do not invent RuntimePlan, Runner, input, shell, memory-write or network authority.",
                "When fresh local observation is sufficient, complete the bounded task.",
                *(
                    (
                        "This is a fresh wake re-entry; do not restore or replay any pre-wake request, run, target or ticket.",
                        "If unknown_effect is true, surface and reassess that uncertainty before any retry decision.",
                    )
                    if self._wake_reentry_context
                    else ()
                ),
            ),
            now_ms=now,
        )

    @staticmethod
    def _projection_source_facts(projection: Any) -> tuple[Any, ...]:
        return tuple(item.source for item in projection.selected if item.source.kind not in {"GOAL", "AUTHORITY", "CONSTRAINT"})

    def wake_reentry_readiness(self) -> dict[str, Any]:
        """Read-only current-product admission facts for V4.449 wake re-entry."""
        provider_registered = bool(
            self.enabled
            and self._provider_host is not None
            and self._provider_host.resolve(self._config.provider_id, self._config.model_id) is not None
        )
        with self._lock:
            state = self._state
            thread_alive = bool(self._thread is not None and self._thread.is_alive())
        return {
            "schema": "resident_brain_wake_reentry_readiness_v0_1",
            "enabled": bool(self.enabled),
            "state": state,
            "thread_alive": thread_alive,
            "provider_id": self._config.provider_id,
            "model_id": self._config.model_id,
            "provider_registered": provider_registered,
            "cognitive_reentry_permitted": bool(
                self.enabled and provider_registered and not thread_alive and state in {LIFECYCLE_READY, LIFECYCLE_STOPPED}
            ),
            "execution_permission_granted": False,
            "old_authorization_reused": False,
            "automatic_execution_resume": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
        }

    def _retire_previous_session_state(self) -> None:
        previous_session_id = str(self._session_id or "").strip()
        if not previous_session_id:
            return
        try:
            session = self._kernel.session(previous_session_id)
        except Exception:
            return
        if session.active_request is not None or session.status not in TERMINAL_STATES:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_RETENTION_SESSION_NOT_QUIESCENT")
        for coordinator, code in (
            (self._observation, "RESIDENT_BRAIN_RETENTION_OBSERVATION_BUSY"),
            (self._tool_bus, "RESIDENT_BRAIN_RETENTION_TOOL_BUSY"),
        ):
            if coordinator is None:
                continue
            diagnostics = coordinator.diagnostics()
            if int(diagnostics.get("operation_lifecycle", {}).get("active_operation_count", 0) or 0) > 0:
                raise ResidentBrainLifecycleError(code)
        if self._observation is not None:
            self._observation.release_session(previous_session_id)
        if self._tool_bus is not None:
            self._tool_bus.release_session(previous_session_id)
        if self._minimal_body is not None:
            self._minimal_body.release_session(previous_session_id)
        if self._controlled_workspace is not None:
            self._controlled_workspace.release_session(previous_session_id)
        retired = self._kernel.retire_terminal_session(previous_session_id)
        self._retired_session_count += 1
        self._last_retired_session = dict(retired)

    def _start_new_session(
        self,
        *,
        goal_ref: str,
        goal_summary: str,
        wake_reentry_context: Mapping[str, Any] | None = None,
    ) -> str:
        with self._kernel.transition_lock:
            if not self.enabled:
                return ""
            with self._lock:
                if self._thread is not None and self._thread.is_alive():
                    return ""
                if self._state not in {LIFECYCLE_READY, LIFECYCLE_STOPPED}:
                    return ""
                self._retire_previous_session_state()
                self._turn_ids.clear()
                self._turn_session_ids.clear()
                self._observation_count = 0
                self._last_observation_result = {}
                self._stop.clear()
                self._started_at_ms = int(self._now_ms())
                self._finished_at_ms = 0
                self._last_error = ""
                self._last_provider_status = ""
                self._last_provider_response = {}
                self._last_route_intent = ""
                self._last_player2_action_result = {}
                self._last_player2_action_fact = None
                self._request_reasoning_candidate_count = 0
                self._request_reasoning_capability_handle_count = 0
                self._request_reasoning_legacy_identity_count = 0
                self._admitted_capability_handle_mediation_count = 0
                self._active_goal_ref = _bounded_text(goal_ref, field="active_goal_ref", limit=512)
                self._active_goal_summary = _bounded_text(goal_summary, field="active_goal_summary", limit=4000)
                self._wake_reentry_context = dict(wake_reentry_context or {})
                self._wake_reentry_session = bool(self._wake_reentry_context)
                session = self._kernel.create_session(
                    goal_ref=self._active_goal_ref,
                    goal_summary=self._active_goal_summary,
                    constraints=(
                        "Resident product owns lifecycle and admission.",
                        (
                            "Current-environment observation and product-owned bounded Resident-body EC2 capabilities are consumable"
                            + (
                                ", and admitted Player-2 PROPOSE_ACTION may use the installed sealed handoff."
                                if self._player2_action_handoff is not None
                                else ". PROPOSE_ACTION remains unavailable because no Player-2 handoff is installed."
                            )
                        ),
                        "Canonical execution authority remains outside this service.",
                        *(
                            (
                                "Wake re-entry created this as a new bounded session after fresh product revalidation.",
                                "No pre-wake request, active turn, RuntimePlan, Runner, input lease, target handle or action ticket is restored.",
                            )
                            if self._wake_reentry_session
                            else ()
                        ),
                    ),
                    policy=BrainTaskPolicy(
                        max_turns=self._config.max_turns,
                        max_elapsed_ms=self._config.max_elapsed_ms,
                        max_outstanding_work=8,
                        max_checkpoints=8,
                        turn_ttl_ms=self._config.turn_ttl_ms,
                    ),
                    now_ms=int(self._now_ms()),
                )
                self._session_id = session.session_id
                self._state = LIFECYCLE_RUNNING
                self._thread = threading.Thread(
                    target=self._run,
                    name="koyori-resident-brain-lifecycle",
                    daemon=True,
                )
                self._thread.start()
                return session.session_id

    def start(self) -> None:
        self._start_new_session(
            goal_ref=self._config.goal_ref,
            goal_summary=self._config.goal_summary,
            wake_reentry_context=None,
        )

    def start_wake_reentry(self, context: Mapping[str, Any]) -> str:
        """Create a fresh BE4 session from a product-revalidated wake handoff."""
        if not isinstance(context, Mapping):
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_WAKE_REENTRY_CONTEXT_REQUIRED")
        required = {
            "event_id", "event_cursor", "wake_id", "task_ref", "goal_ref", "unknown_effect",
            "revalidation_requirements", "revalidation", "revalidation_digest",
            "fresh_request_required", "fresh_evidence_required", "stale_execution_tickets_invalidated",
            "old_request_resumed", "old_run_resumed", "unknown_effect_must_be_reassessed_before_retry",
        }
        missing = sorted(required - set(context))
        if missing:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_WAKE_REENTRY_FIELD_MISSING:" + ",".join(missing))
        if context.get("fresh_request_required") is not True or context.get("fresh_evidence_required") is not True:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_WAKE_REENTRY_FRESHNESS_REQUIRED")
        if context.get("stale_execution_tickets_invalidated") is not True:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_WAKE_REENTRY_STALE_TICKETS_NOT_INVALIDATED")
        if context.get("old_request_resumed") is not False or context.get("old_run_resumed") is not False:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_WAKE_REENTRY_OLD_WORK_RESTORE_FORBIDDEN")
        goal_ref = _bounded_text(context.get("goal_ref"), field="wake_goal_ref", limit=512)
        task_ref = _bounded_text(context.get("task_ref"), field="wake_task_ref", limit=512)
        checkpoint = str(context.get("checkpoint_ref", "") or "").strip()[:512]
        last_step = str(context.get("last_verified_step", "") or "").strip()[:1024]
        unknown_effect = bool(context.get("unknown_effect", False))
        summary = (
            f"Fresh wake re-entry for {task_ref}. Last verified step: {last_step or 'none recorded'}. "
            f"Checkpoint: {checkpoint or 'none recorded'}. Unknown prior effect: {str(unknown_effect).lower()}. "
            "Reassess current evidence before deciding whether any new action request is appropriate."
        )
        return self._start_new_session(
            goal_ref=goal_ref,
            goal_summary=summary,
            wake_reentry_context=dict(context),
        )

    def _fail(self, reason: str) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            self._last_error = str(reason)[:2000]
            self._state = LIFECYCLE_FAILED
            self._finished_at_ms = int(self._now_ms())

    def _find_work_ref(self, route_ticket_id: str, *, work_kind: str) -> str:
        session = self._kernel.session(self._session_id)
        for item in session.pending_work():
            if item.route_ticket_id == route_ticket_id and item.work_kind == work_kind:
                return item.work_ref
        raise ResidentBrainLifecycleError(f"RESIDENT_BRAIN_WORK_NOT_FOUND:{work_kind}")

    def _run(self) -> None:
        assert self._provider_host is not None
        assert self._observation is not None
        try:
            while not self._stop.is_set():
                session = self._kernel.session(self._session_id)
                if session.status in TERMINAL_STATES:
                    with self._lock:
                        self._state = LIFECYCLE_COMPLETED if session.status == "COMPLETED" else LIFECYCLE_CANCELLED
                        self._finished_at_ms = int(self._now_ms())
                    return
                if session.status == "PAUSED":
                    with self._lock:
                        self._state = LIFECYCLE_PAUSED
                        self._finished_at_ms = int(self._now_ms())
                    return

                projection = self._projection()
                with self._kernel.transition_lock:
                    if self._stop.is_set() or session.status in TERMINAL_STATES:
                        return
                    request = self._kernel.begin_turn(self._session_id, projection, now_ms=int(self._now_ms()))
                    with self._lock:
                        self._turn_ids.append(request.turn_id)
                        self._turn_session_ids.append(request.session_id)

                invocation = self._provider_host.invoke(
                    projection,
                    request,
                    provider_id=self._config.provider_id,
                    model_id=self._config.model_id,
                    # BE2 owns the authoritative provider/request deadline intersection.
                    # Pass the configured upper bound unchanged; duplicating TTL arithmetic
                    # here creates an avoidable millisecond race at the layer boundary.
                    timeout_ms=self._config.provider_timeout_ms,
                    cancel_event=session.cancellation_event,
                )
                with self._kernel.transition_lock:
                    if session.cancellation_event.is_set() or session.active_request is not request:
                        return
                    with self._lock:
                        self._last_provider_status = invocation.status
                    if self._stop.is_set():
                        try:
                            if self._kernel.session(self._session_id).active_request is not None:
                                self._kernel.abandon_active_turn(
                                    self._session_id,
                                    reason_ref="resident_brain_shutdown_during_provider_turn",
                                    now_ms=int(self._now_ms()),
                                    request_id=request.request_id,
                                )
                        except Exception:
                            pass
                        return
                    if invocation.status != "COMPLETED" or invocation.response is None:
                        self._kernel.abandon_active_turn(
                            self._session_id,
                            reason_ref=(invocation.error_code or f"provider:{invocation.status}"),
                            now_ms=int(self._now_ms()),
                            request_id=request.request_id,
                        )
                        provider_reason = invocation.error_code or f"RESIDENT_BRAIN_PROVIDER_{invocation.status}"
                        provider_detail = str(invocation.detail or "").strip()
                        self._fail(
                            f"{provider_reason}:{provider_detail[:512]}"
                            if provider_detail
                            else provider_reason
                        )
                        return

                    response = invocation.response
                    with self._lock:
                        self._last_provider_response = {
                            "disposition": str(response.disposition or ""),
                            "summary": str(response.summary or "")[:1000],
                            "error_code": str(response.error_code or "")[:512],
                            "intent_kind": str(response.intent.intent_kind if response.intent is not None else ""),
                            "capability_handle": str(response.intent.capability_handle if response.intent is not None else ""),
                            "subject_ref": str(response.intent.subject_ref if response.intent is not None else ""),
                            "candidate_ref": str(response.intent.candidate_ref if response.intent is not None else ""),
                            "evidence_ref_count": len(response.intent.evidence_refs) if response.intent is not None else 0,
                            "evidence_refs": list(response.intent.evidence_refs[:8]) if response.intent is not None else [],
                            "constraint_refs": list(response.intent.constraint_refs[:8]) if response.intent is not None else [],
                            "argument_keys": sorted(str(key) for key in response.intent.arguments.keys()) if response.intent is not None else [],
                        }
                        if (
                            response.disposition == "CANDIDATE"
                            and response.intent is not None
                            and response.intent.intent_kind == "REQUEST_REASONING"
                        ):
                            self._request_reasoning_candidate_count += 1
                            if str(response.intent.capability_handle or "").strip():
                                self._request_reasoning_capability_handle_count += 1
                            if (
                                str(response.intent.subject_ref or "").strip()
                                or str(response.intent.candidate_ref or "").strip()
                                or bool(response.intent.evidence_refs)
                                or bool(response.intent.constraint_refs)
                            ):
                                self._request_reasoning_legacy_identity_count += 1

                    # BE0 deliberately allows legal provider outcomes with no route
                    # candidate (NO_ACTION / UNAVAILABLE).  BE3 is an *intent admission*
                    # layer and should only see CANDIDATE responses.  Treating a legal
                    # non-candidate provider outcome as BE3 rejection conflates model
                    # semantics with protocol failure and makes a healthy adapter look
                    # crashed.  Pause the bounded task instead; do not auto-retry or
                    # invent a route.  RTU2 will later make the unresolved task
                    # responsibility durable across this pause.
                    if response.disposition != "CANDIDATE" or response.intent is None:
                        semantic_reason = (
                            f"provider:{str(response.disposition or 'NO_CANDIDATE').lower()}"
                            + (f":{response.error_code}" if response.error_code else "")
                        )
                        self._kernel.abandon_active_turn(
                            self._session_id,
                            reason_ref=semantic_reason[:512],
                            now_ms=int(self._now_ms()),
                            request_id=request.request_id,
                        )
                        with self._lock:
                            self._state = LIFECYCLE_PAUSED
                            self._finished_at_ms = int(self._now_ms())
                            self._last_error = ""
                        return

                    authoritative_subject_refs = tuple(
                        dict.fromkeys(
                            (self._observation.authoritative_capability_refs() if self._observation is not None else ())
                            + (self._tool_bus.authoritative_capability_refs() if self._tool_bus is not None else ())
                        )
                    )
                    admission = self._router.admit(
                        request,
                        invocation.response,
                        current_scope=BrainIntentAdmissionScope.from_request(
                            request,
                            authoritative_subject_refs=authoritative_subject_refs,
                            authoritative_capability_pairs=(
                                self._tool_bus.authoritative_capability_pairs()
                                if self._tool_bus is not None
                                else ()
                            ),
                            authoritative_readonly_capability_pairs=(
                                self._tool_bus.authoritative_readonly_capability_pairs()
                                if self._tool_bus is not None
                                else ()
                            ),
                            authoritative_capability_handles=(
                                self._tool_bus.authoritative_capability_handle_records(self._session_id)
                                if self._tool_bus is not None and self._session_id
                                else ()
                            ),
                        ),
                        now_ms=int(self._now_ms()),
                    )
                    if not admission.admitted or admission.ticket is None:
                        self._kernel.abandon_active_turn(
                            self._session_id,
                            reason_ref=admission.reason or "RESIDENT_BRAIN_BE3_REJECTED",
                            now_ms=int(self._now_ms()),
                            request_id=request.request_id,
                        )
                        self._fail(admission.reason or "RESIDENT_BRAIN_BE3_REJECTED")
                        return

                    ticket = admission.ticket
                    with self._lock:
                        self._last_route_intent = ticket.intent_kind
                        if (
                            ticket.intent_kind == "REQUEST_REASONING"
                            and bool(admission.diagnostics.get("capability_handle_mediation_used", False))
                        ):
                            self._admitted_capability_handle_mediation_count += 1
                    self._kernel.accept_route_ticket(
                        self._session_id,
                        request,
                        ticket,
                        now_ms=int(self._now_ms()),
                    )

                with self._kernel.transition_lock:
                    if session.cancellation_event.is_set():
                        return
                    if ticket.intent_kind == "RESPOND":
                        if self._interaction is None:
                            self._fail("RESIDENT_BRAIN_INTERACTION_OWNER_UNAVAILABLE")
                            return
                        work_ref = self._find_work_ref(
                            ticket.route_ticket_id,
                            work_kind="CONVERSATION_RESPONSE",
                        )
                        self._interaction.consume_response(
                            session_id=self._session_id,
                            work_ref=work_ref,
                            now_ms=int(self._now_ms()),
                        )
                        # A published response is a product-visible result, not
                        # itself a Brain-session control command.  If BE4 still has
                        # turn budget, the same session may continue; if this was the
                        # final legal turn, accept_route_ticket already marked the
                        # session EXHAUSTED and consume_response only terminal-drains
                        # that already-admitted response without reopening BE4.
                        continue

                    if ticket.intent_kind == "ASK_USER":
                        if self._interaction is None:
                            self._fail("RESIDENT_BRAIN_INTERACTION_OWNER_UNAVAILABLE")
                            return
                        work_ref = self._find_work_ref(
                            ticket.route_ticket_id,
                            work_kind="USER_QUERY",
                        )
                        self._interaction.consume_user_query(
                            session_id=self._session_id,
                            work_ref=work_ref,
                            now_ms=int(self._now_ms()),
                        )
                        self._kernel.pause(self._session_id, now_ms=int(self._now_ms()))
                        with self._lock:
                            self._state = LIFECYCLE_PAUSED
                            self._finished_at_ms = int(self._now_ms())
                            self._last_error = ""
                        return

                    if ticket.intent_kind == "PROPOSE_MEMORY":
                        if self._interaction is None:
                            self._fail("RESIDENT_BRAIN_INTERACTION_OWNER_UNAVAILABLE")
                            return
                        work_ref = self._find_work_ref(
                            ticket.route_ticket_id,
                            work_kind="MEMORY_REVIEW_PROPOSAL",
                        )
                        self._interaction.consume_memory_proposal(
                            session_id=self._session_id,
                            work_ref=work_ref,
                            now_ms=int(self._now_ms()),
                        )
                        # Provider memory intent stays candidate-only in the existing
                        # EC4 review owner.  Pause until explicit product review;
                        # OC2 never turns a proposal into durable memory.
                        self._kernel.pause(self._session_id, now_ms=int(self._now_ms()))
                        with self._lock:
                            self._state = LIFECYCLE_PAUSED
                            self._finished_at_ms = int(self._now_ms())
                            self._last_error = ""
                        return

                if ticket.intent_kind == "REQUEST_OBSERVATION":
                    work_ref = self._find_work_ref(ticket.route_ticket_id, work_kind="OBSERVATION_REQUEST")
                    # Re-project using the exact turn facts as preserved evidence plus a
                    # fresh Resident snapshot.  Original evidence is not re-timestamped;
                    # BE1 recomputes freshness at the new current time.
                    observation_projection = self._projection(
                        preserved_facts=self._projection_source_facts(projection)
                    )
                    plan = self._observation.create_plan(
                        session_id=self._session_id,
                        work_ref=work_ref,
                        current_projection=observation_projection,
                        now_ms=int(self._now_ms()),
                    )
                    result = self._observation.perform_plan(plan.plan_id)
                    with self._kernel.transition_lock:
                        if session.cancellation_event.is_set():
                            return
                        with self._lock:
                            self._last_observation_result = result.to_dict()
                            self._observation_count += 1
                    if not result.ok:
                        self._fail(result.reason or "RESIDENT_BRAIN_OBSERVATION_FAILED")
                        return
                    continue

                if ticket.intent_kind == "REQUEST_REASONING":
                    if self._tool_bus is None:
                        self._fail("RESIDENT_BRAIN_TOOL_BUS_UNAVAILABLE")
                        return
                    work_ref = self._find_work_ref(ticket.route_ticket_id, work_kind="REASONING_REQUEST")
                    tool_projection = self._projection(
                        preserved_facts=self._projection_source_facts(projection)
                    )
                    plan = self._tool_bus.create_plan(
                        session_id=self._session_id,
                        work_ref=work_ref,
                        current_projection=tool_projection,
                        now_ms=int(self._now_ms()),
                    )
                    # EC2 terminalizes the requested work item and projects a typed
                    # result even for known business failure, timeout, cancellation or
                    # effect-unknown.  Those are Brain-visible outcomes, not lifecycle
                    # crashes; the same BE4 task gets the next turn to re-read/revise.
                    self._tool_bus.perform_plan(plan.plan_id)
                    continue

                if ticket.intent_kind == "PROPOSE_ACTION":
                    if self._player2_action_handoff is None:
                        self._fail("RESIDENT_BRAIN_PLAYER2_ACTION_HANDOFF_UNAVAILABLE")
                        return
                    work_ref = self._find_work_ref(ticket.route_ticket_id, work_kind="ACTION_PROPOSAL")
                    result = self._player2_action_handoff.consume(
                        self._kernel,
                        session_id=self._session_id,
                        work_ref=work_ref,
                        now_ms=int(self._now_ms()),
                    )
                    with self._kernel.transition_lock:
                        if session.cancellation_event.is_set():
                            return
                        with self._lock:
                            self._last_player2_action_result = result.safe_dict()
                            self._last_player2_action_fact = result.recent_action_fact
                    if result.executed:
                        # BE5/P2S0 terminalized the exact pending work and projected
                        # a safe RECENT_ACTION_RESULT.  The same BE4 session gets the
                        # next provider turn; no hidden retry or new action is minted.
                        continue
                    if result.pause_required:
                        self._kernel.pause(self._session_id, now_ms=int(self._now_ms()))
                        with self._lock:
                            self._state = LIFECYCLE_PAUSED
                            self._finished_at_ms = int(self._now_ms())
                            self._last_error = ""
                        return
                    if result.status == STATUS_PLAYER2_ACTION_INCOMPLETE:
                        self._fail("RESIDENT_BRAIN_PLAYER2_ACTION_INCOMPLETE")
                        return
                    self._fail(f"RESIDENT_BRAIN_PLAYER2_ACTION_UNEXPECTED:{result.status}")
                    return

                if ticket.intent_kind == "COMPLETE":
                    with self._lock:
                        self._state = LIFECYCLE_COMPLETED
                        self._finished_at_ms = int(self._now_ms())
                    return
                if ticket.intent_kind == "WAIT":
                    with self._lock:
                        self._state = LIFECYCLE_PAUSED
                        self._finished_at_ms = int(self._now_ms())
                    return
                if ticket.intent_kind == "CANCEL":
                    with self._lock:
                        self._state = LIFECYCLE_CANCELLED
                        self._finished_at_ms = int(self._now_ms())
                    return

                # Foundation scope is intentionally narrow.  BE3/BE4 may know other
                # typed routes, but this lifecycle owner does not consume them yet.
                self._fail(f"RESIDENT_BRAIN_ROUTE_NOT_CONSUMED:{ticket.intent_kind}")
                return
        except Exception as exc:
            try:
                session = self._kernel.session(self._session_id)
                if session.active_request is not None:
                    self._kernel.abandon_active_turn(
                        self._session_id,
                        reason_ref=f"resident_brain_exception:{type(exc).__name__}",
                        now_ms=int(self._now_ms()),
                        request_id=request.request_id,
                    )
            except Exception:
                pass
            self._fail(f"{type(exc).__name__}: {exc}")
        finally:
            with self._lock:
                if not self._stop.is_set() and self._session_id and self._kernel.session(self._session_id).cancellation_event.is_set():
                    self._state = LIFECYCLE_CANCELLED
                if self._finished_at_ms <= 0:
                    self._finished_at_ms = int(self._now_ms())

    @staticmethod
    def _memory_display_text(value: Any) -> str:
        if isinstance(value, Mapping):
            direct = str(value.get("text", "") or "").strip()
            if direct:
                return direct[:2000]
        text = str(value or "").strip()
        return text[:2000]

    def _ensure_provider_host(self):
        """One Host construction site for configured startup and explicit turns."""
        if self._provider_host is None:
            path = (self._config.resolve_registry_path(self._project_root) if self._config.provider_registry_path
                else self._project_root / "config/resident_brain_provider_registry.json")
            self._provider_host = BrainProviderHost.from_registry_file(
                path, project_root=self._project_root,
                device_health_service=self._device_health_supplier)

    def _ensure_observation_owner(self):
        if self._observation is None:
            binding = BrainObservationCapabilityBinding(binding_id=DEFAULT_OBSERVATION_BINDING_ID,
                capability_ref=DEFAULT_OBSERVATION_CAPABILITY_REF, owner_id=DEFAULT_OBSERVATION_OWNER_ID,
                target_ref=DEFAULT_OBSERVATION_TARGET_REF, source_kinds=("SCENE_STATE",), artifact_role_kind_map=(),
                deadline_ms=self._config.observation_deadline_ms, max_fresh_age_ms=self._config.observation_deadline_ms,
                max_evidence_items=4, max_attachment_items=1)
            owner = make_resident_cognition_observation_owner(self._visual_context_service,
                owner_id=DEFAULT_OBSERVATION_OWNER_ID, target_ref=DEFAULT_OBSERVATION_TARGET_REF,
                evidence_ttl_ms=max(30_000, self._config.observation_deadline_ms * 2), now_ms=self._now_ms)
            self._observation = BrainActivePerceptionCoordinator(self._kernel, bindings=(binding,),
                owners={DEFAULT_OBSERVATION_OWNER_ID: owner})

    def _proposal_observation_availability(self):
        if self._resident_host is None or not callable(getattr(self._visual_context_service, "materialize_cognition_evidence", None)):
            return {"available": False, "reason": "RESIDENT_OBSERVATION_OWNER_UNAVAILABLE"}
        value = self._resident_host.environment_snapshot()
        value = value.to_dict() if hasattr(value, "to_dict") else value
        available = bool(value.get("source_blueprint_path") and value.get("configured_mode") != "DISABLED" and not value.get("closed"))
        return {"available": available, "reason": "CONFIGURED_READONLY_SOURCE" if available else "RESIDENT_OBSERVATION_SOURCE_UNAVAILABLE"}

    def _project_task_plan_fact(self):
        """Read PJF Home selection, then PJF5/3 and the plan content authority."""
        from automation_studio.project_task_plan import ProjectTaskPlanService
        if self._project_home_store is None:
            return None
        home = self._project_home_store.load()
        entry = next((e for e in home.entries if e.project_id == home.active_project_id), None)
        if entry is None:
            return None
        try:
            plan = ProjectTaskPlanService(entry.manifest_path).selected()
            return brain_source_fact_from_task_plan(plan) if plan is not None else None
        except (OSError, ValueError) as exc:
            # A missing/drifted plan is not its last-known content or live state.
            return create_brain_context_source_fact(kind="USER_CONTEXT", ref="project.task-plan.unavailable",
                source_schema="project_task_plan_readonly_context_v1",
                payload={"definition_only": True, "status": "UNAVAILABLE", "reason": type(exc).__name__},
                summary="Selected Project task plan is unavailable; no plan content or task progress is asserted.",
                observed_at_ms=1, freshness="NOT_APPLICABLE")

    def _autonomous_goal_planning_fact(self, goal_summary: str, scene: Mapping[str, Any], now_ms: int):
        """Read-only SC3 route hint over the existing approved registry; zero execution authority."""
        text = str(goal_summary or "").strip()
        if not text or not isinstance(scene, Mapping) or scene.get("fresh") is not True:
            return None
        handoff = self._player2_action_handoff
        registry = getattr(handoff, "capability_registry", None)
        if registry is None:
            return None
        try:
            from automation_studio.learned_capability_composition import resolve_goal_request
            from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
            from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
            from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
            resolved = resolve_goal_request(text, registry)
            predicate = resolved.get("goal_predicate") or {}
            if predicate.get("kind") not in {"scene_state_predicate", "observed_horizontal_destination"}:
                return None
            semantic_index = LearnedCapabilitySemanticIndexRepository(registry.root, registry_repository=registry)
            semantic_index.synchronize()
            activation = CognitionSemanticCompositionActivation(semantic_index=semantic_index)
            env_ctx = (scene.get("scene_context") or {}) if isinstance(scene.get("scene_context"), Mapping) else {}
            context = CognitionCandidateApplicabilityContext(
                goal_id="brain.goal.preview",
                environment_contract_id=str(env_ctx.get("environment_contract_id", "") or ""),
                learning_scope_id=str(env_ctx.get("learning_scope_id", "") or ""),
                source_run_id="brain.goal.preview",
                source_blueprint_path="",
                source_kind="resident_brain_preview",
            )
            planned = activation.activate(
                scene_state=scene,
                product_context=context,
                goal_ref="brain.goal.preview",
                goal_predicate=predicate,
                goal_intent=str(resolved.get("goal_intent", "")),
                composition_family=str(resolved.get("composition_family", "")),
                side_effect_policy="SEND_INPUT",
                stepwise=True,
            )
            planning_dict = dict(planned.planning_result or {})
            proposal_dict = dict(planned.proposal or {})
            route = [
                {
                    "ordinal": int(step.get("ordinal", idx)),
                    "capability_id": str(step.get("capability_id", "")),
                    "revision": str(step.get("revision", "")),
                    "establishes_scene_path": str(step.get("establishes_scene_path", "")),
                }
                for idx, step in enumerate(proposal_dict.get("planned_route") or proposal_dict.get("steps") or (), 1)
                if isinstance(step, Mapping)
            ]
            missing = sorted({
                str(item).split(":", 1)[1]
                for item in planning_dict.get("diagnostics", ())
                if isinstance(item, str) and item.startswith("MISSING_SCENE_PATH:")
            })
            return create_brain_context_source_fact(
                kind="FRESH_EVIDENCE",
                ref="resident.autonomous-goal-plan",
                source_schema="semantic_composition_plan_preview_v0_1",
                payload={
                    "activated": bool(planned.activated),
                    "reason": str(planned.reason or ""),
                    "planned_route": route,
                    "missing_scene_paths": missing,
                    "runtime_candidate": planning_dict.get("runtime_candidate"),
                    "execution_authority": False,
                },
                summary="Read-only autonomous multi-step route preview; grants no execution authority.",
                observed_at_ms=now_ms,
                expires_at_ms=now_ms + 30_000,
                freshness="FRESH",
            )
        except (ValueError, KeyError, OSError):
            return None

    def _proposal_context(self, *, include_scene=False, allow_observation=False, prepare_action=False, readback=None, goal_summary=""):
        """Read the existing Resident snapshot; disclose no memory, paths or pixels."""
        value = self._context_service.current(refresh_observation=False)
        if readback is not None:
            readback["context"] = value
        sample = value.get("sample", value)
        state = sample.get("projection", {})
        task = {k: state.get(k, "") for k in ("active_run_id", "active_request_id", "active_request_kind", "host_epoch")}
        public = {"state": state.get("state", "UNKNOWN"), **task}
        now = int(self._now_ms())
        sampled = int(sample.get("sampled_at_ms", now))
        facts = [create_brain_context_source_fact(kind="WORLD_STATE", ref="resident.current-task",
            source_schema="resident_state_projection_v0_1", payload=public, summary="Current public Resident task state.",
            observed_at_ms=sampled, expires_at_ms=0 if prepare_action is True else sampled + 30_000,
            freshness="NOT_APPLICABLE" if prepare_action is True else "FRESH")]
        observation = sample.get("observation", {})
        scene = observation.get("scene_state", observation)
        frame = scene.get("perception", {}).get("frame_manifest", {})
        source = {k: frame.get(k) for k in ("materialization_id", "source_generation", "backend_generation", "device_generation", "window_generation")}
        captured = frame.get("captured_at_monotonic")
        ttl = int(scene.get("expires_at_ms", 0)) - int(scene.get("observed_at_ms", 0))
        if include_scene is True and captured is not None and ttl > 0:
            # BE1 uses epoch time; retain the true frame age across that conversion.
            from automation_studio.scene_state_source import project_scene_state_age_validity
            moment = time.monotonic()
            validity = project_scene_state_age_validity(scene, now_ms=moment * 1000)
            observed = now - int((moment - float(captured)) * 1000)
            payload = {"frame_ref": str(frame.get("frame_id", "")), "source_ref": sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()}
            if prepare_action is True:
                payload.update(facts=scene.get("facts", {}), text=scene.get("text", {}), generations={k: v for k, v in source.items() if k != "materialization_id"}, historical_only=True)
            facts.append(create_brain_context_source_fact(kind="FRESH_EVIDENCE", ref="resident.current-scene",
                source_schema="scene_state_v0_1", payload=payload,
                summary="Historical Observer facts for skill selection only; never current action grounding." if prepare_action is True else "Existing scene frame metadata only; no pixels or private facts.",
                observed_at_ms=observed, expires_at_ms=observed + ttl,
                freshness="STALE" if prepare_action is True else ("FRESH" if validity.is_current else "UNKNOWN")))
        scene_version = ({"frame_id": frame.get("frame_id"), "captured_at_monotonic": captured,
            "observed_at_ms": scene.get("observed_at_ms"), "expires_at_ms": scene.get("expires_at_ms"),
            "fresh": scene.get("fresh")} if include_scene is True and prepare_action is not True else None)
        environment = sample.get("environment", {})
        configuration = {k: environment.get(k) for k in ("configured_source_identity", "configuration_revision")}
        resident_binding = environment.get("observation_binding", {})
        # A materialization id is a session instance, not the configured source.
        # Only the formal Resident Owner's binding can establish this distinction.
        signature_source = ({k: v for k, v in source.items() if k != "materialization_id"}
            if resident_binding else source)
        signature = sha256(json.dumps({"task": public, "source": signature_source, "scene_version": scene_version,
            "resident_observation_binding": resident_binding,
            "observation_configuration": configuration}, sort_keys=True).encode()).hexdigest()
        if allow_observation is True:
            facts.extend(self._observation.available_capability_source_facts(now_ms=now))
            for fact in self._observation.recent_observation_source_facts(self._session_id):
                if fact.source_schema == BRAIN_OBSERVATION_RESULT_SCHEMA:
                    facts.append(fact)
                    continue
                scene_payload = fact.payload
                manifest = scene_payload.get("perception", {}).get("frame_manifest", {})
                public_scene = {"frame_id": scene_payload.get("frame_id", manifest.get("frame_id")),
                    "facts": scene_payload.get("facts", {}), "text": scene_payload.get("text", {}),
                    "source_ref": sha256(json.dumps({k: manifest.get(k) for k in source}, sort_keys=True).encode()).hexdigest(),
                    "generations": {k: manifest.get(k) for k in ("source_generation", "backend_generation", "device_generation", "window_generation")}}
                facts.append(create_brain_context_source_fact(kind=fact.kind, ref=fact.ref,
                    source_schema=fact.source_schema, payload={"observation": public_scene, "historical_only": include_scene is not True},
                    summary=fact.summary if include_scene is True else "Historical observation record; not current SceneState evidence.",
                    observed_at_ms=fact.observed_at_ms, expires_at_ms=fact.expires_at_ms,
                    freshness=fact.freshness if include_scene is True else "STALE", priority=fact.priority,
                    source_content_hash=fact.source_content_hash, provenance_refs=fact.provenance_refs))
        binding = {"task": public, "configuration": configuration, "source": source, "resident_observation": resident_binding}
        if prepare_action is True and self._player2_action_handoff is None:
            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_PLAYER2_HANDOFF_UNAVAILABLE")
        if prepare_action is True or (readback is not None and self._player2_action_handoff is not None):
            result = self._player2_action_handoff.capability_registry.query(
                LearnedCapabilityRegistryQuery.create("resident.proposal.skills",
                    allowed_admission_states=("approved",), max_results=32),
                ensure_current=True)
            if readback is not None:
                registry = self._player2_action_handoff.capability_registry
                library = registry.library_repository.load().state
                readback.update(registry={**registry.snapshot(ensure_current=False), "root": str(registry.root)},
                    library={"root": str(registry.library_repository.root), "revision": library["revision"],
                        "state_hash": library["state_hash"]}, catalog=result.to_dict())
            if prepare_action is True:
                facts.extend(brain_source_facts_from_capability_result(result.to_dict(), now_ms=now))
                signature = sha256((signature + result.registry_revision).encode()).hexdigest()
                if self._last_player2_action_fact is not None and self._proposal.get("session_id") == self._session_id:
                    facts.append(self._last_player2_action_fact)
        plan_fact = self._project_task_plan_fact()
        if plan_fact is not None:
            facts.append(plan_fact)
            signature = sha256((signature + plan_fact.source_content_hash).encode()).hexdigest()
        if include_scene is True and goal_summary:
            auto_fact = self._autonomous_goal_planning_fact(goal_summary, scene, now)
            if auto_fact is not None:
                facts.append(auto_fact)
                signature = sha256((signature + auto_fact.source_content_hash).encode()).hexdigest()
        return tuple(facts), signature, binding

    def proposal(self, *, action="snapshot", goal_summary="", provider_id="", model_id="", cloud_consent=False, session_id="", include_scene=False, allow_observation=False, prepare_action=False, request_id="", blueprint_sha256="", execution_approved=False, live_input=False):
        """One explicit advisory turn, sharing this Owner's thread, BE2 Host and BE4 kernel."""
        if action == "cancel":
            accepted = self.cancel_session(session_id, reason="user_cancelled_brain_proposal")
            with self._lock:
                if accepted and self._proposal.get("session_id") == session_id:
                    self._proposal.update(state="CANCELLED", reason="USER_CANCELLED")
            return {"accepted": accepted, **self.proposal()}
        if action == "execute":
            return self._execute_selected_skill(session_id=session_id, request_id=request_id,
                blueprint_sha256=blueprint_sha256, execution_approved=execution_approved, live_input=live_input)
        with self._kernel.transition_lock, self._lock:
            self._ensure_provider_host()
            availability = self._proposal_observation_availability()
            if action == "snapshot":
                if allow_observation is True and availability["available"]:
                    self._ensure_observation_owner()
                readback = {}
                facts, _, _ = self._proposal_context(include_scene=include_scene,
                    allow_observation=allow_observation is True and availability["available"], prepare_action=prepare_action,
                    readback=readback)
                if self._proposal:
                    self._proposal["execution_recovery"] = self._execution_recovery(
                        registry_revision=readback.get("registry", {}).get("registry_revision"))
                return {"schema": "resident_brain_proposal_v0_1", "proposal": dict(self._proposal),
                    "providers": self._provider_host.diagnostics()["registered_identities"],
                    "context_scope": "TASK_AND_SCENE" if include_scene is True else ("TASK_AND_OBSERVATION_HISTORY" if allow_observation is True else "TASK_ONLY"),
                    "observation_availability": availability,
                    "live_input_session_permission": bool(getattr(getattr(self._player2_action_handoff, "live_execution", None), "session_permission", False)),
                    "session": self._kernel.session(self._session_id).to_dict() if self._session_id else {},
                    "public_context": [f.to_dict() for f in facts], "local_readback": readback, "execution_authority": False,
                    "memory_write_authority": False, "automatic_followup": False}
            if action not in {"submit", "continue"}:
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_PROPOSAL_ACTION_INVALID")
            if self._thread is not None and self._thread.is_alive():
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_SESSION_BUSY")
            if prepare_action is True and include_scene is not True:
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_ACTION_REQUIRES_CURRENT_SCENE")
            spec = self._provider_host.resolve(provider_id, model_id)
            if spec is None:
                raise ResidentBrainLifecycleError("BE2_PROVIDER_NOT_REGISTERED")
            if spec.network_scope == "OFFICIAL_HTTPS" and cloud_consent is not True:
                raise ResidentBrainLifecycleError("BE2_CLOUD_PROJECTION_NOT_AUTHORIZED")
            if allow_observation is True:
                if not availability["available"]:
                    raise ResidentBrainLifecycleError(availability["reason"])
                self._ensure_observation_owner()
            if prepare_action is True:
                prepared_facts, _, _ = self._proposal_context(include_scene=True, prepare_action=True)
                if not any(f.ref == "resident.current-scene" and (f.payload.get("facts") or f.payload.get("text")) for f in prepared_facts) and not (action == "continue" and self._proposal.get("execution_result")):
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_SEMANTIC_FACTS_REQUIRED")
                if not any(f.source_schema == "learned_capability_registry_entry_v0_1" for f in prepared_facts):
                    raise ResidentBrainLifecycleError("P2S0_NO_ADMITTED_LEARNED_SKILL")
            history = []
            observation_result = {}
            if action == "continue":
                if not session_id or session_id != self._session_id or not (self._proposal.get("observation_enabled") or self._proposal.get("action_preparation_enabled")):
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONTINUATION_SESSION_MISMATCH")
                if allow_observation is not True and not self._proposal.get("action_preparation_enabled"):
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONTINUATION_MODE_CHANGED")
                if bool(prepare_action) != self._proposal.get("action_preparation_enabled", False):
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONTINUATION_MODE_CHANGED")
                _, identity, _ = self._proposal_context(allow_observation=allow_observation)
                if identity != self._proposal["task_context_signature"]:
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONTINUATION_CONTEXT_SUPERSEDED")
                session = self._kernel.resume(session_id, now_ms=int(self._now_ms()))
                history = [*self._proposal.get("previous_turns", []),
                    {k: v for k, v in self._proposal.items() if k != "previous_turns"}]
                observation_result = self._proposal.get("observation_result", {})
            else:
                goal = _bounded_text(goal_summary, field="goal_summary", limit=4000)
                if self._session_id:
                    if not self._proposal or self._proposal["session_id"] != self._session_id:
                        raise ResidentBrainLifecycleError("RESIDENT_BRAIN_EXISTING_SESSION_ACTIVE")
                    if self._kernel.session(self._session_id).status not in TERMINAL_STATES:
                        self._kernel.cancel(self._session_id, now_ms=int(self._now_ms()))
                    self._retire_previous_session_state()
                session = self._kernel.create_session(goal_ref="goal:user:" + sha256(goal.encode()).hexdigest()[:24],
                    goal_summary=goal, constraints=("One explicit Brain turn only; no execution, tools or memory writes.",
                        ("Available routes: RESPOND, ASK_USER, REQUEST_OBSERVATION, SELECT_SKILL, WAIT, CANCEL, COMPLETE. SELECT_SKILL chooses one supplied approved Registry capability using historical background only. It is not PROPOSE_ACTION or execution approval; the local body needs a new observation after independent user authorization."
                            if prepare_action is True else "Available routes: RESPOND, ASK_USER, REQUEST_OBSERVATION, WAIT, CANCEL, COMPLETE."),
                        "REQUEST_OBSERVATION may consume the advertised read-only capability once; all other work stays unexecuted. No automatic next model turn."
                        if allow_observation is True else "All work remains unexecuted."),
                    policy=BrainTaskPolicy(max_turns=8 if prepare_action is True else (4 if allow_observation is True else 2), max_elapsed_ms=600000 if prepare_action is True else 120000, turn_ttl_ms=90000), now_ms=int(self._now_ms()))
                self._session_id = session.session_id
            facts, signature, binding = self._proposal_context(include_scene=include_scene, allow_observation=allow_observation, prepare_action=prepare_action, goal_summary=session.goal_summary)
            _, task_signature, _ = self._proposal_context(allow_observation=allow_observation)
            self._stop.clear()
            projection = project_brain_context(goal_ref=session.goal_ref, goal_summary=session.goal_summary, source_facts=facts,
                constraints=session.constraints, now_ms=int(self._now_ms()),
                policy=BrainContextProjectionPolicy(include_stale=prepare_action is True or (allow_observation is True and include_scene is not True)))
            request = self._kernel.begin_turn(session.session_id, projection, now_ms=int(self._now_ms()))
            self._proposal = {"state": "REQUESTING", "session_id": session.session_id, "task_id": session.goal_ref,
                "turn_id": request.turn_id, "request_id": request.request_id, "request_version": request.context_digest,
                "provider_id": provider_id, "model_id": model_id, "source": "explicit_user_proposal",
                "context_scope": "TASK_AND_SCENE" if include_scene is True else ("TASK_AND_OBSERVATION_HISTORY" if allow_observation is True else "TASK_ONLY"),
                "context_signature": signature,
                "task_context_signature": task_signature, "observation_enabled": allow_observation is True,
                "action_preparation_enabled": prepare_action is True,
                "observation_result": observation_result, "previous_turns": history,
                "snapshot": projection.to_dict(), "reason": "", "executed": False}
            self._state = LIFECYCLE_RUNNING
            self._thread = threading.Thread(target=self._run_proposal,
                args=(session, projection, request, facts, signature, provider_id, model_id, cloud_consent, include_scene, allow_observation, binding, prepare_action),
                name="resident-brain-proposal", daemon=True)
            self._thread.start()
            return {"accepted": True, "proposal": dict(self._proposal)}

    def _run_proposal(self, session, projection, request, facts, signature, provider_id, model_id, cloud_consent, include_scene, allow_observation, binding, prepare_action):
        try:
            result = self._provider_host.invoke(projection, request, provider_id=provider_id, model_id=model_id,
                timeout_ms=90000, cancel_event=session.cancellation_event, cloud_consent=cloud_consent)
            with self._kernel.transition_lock, self._lock:
                self._proposal["provider_result"] = result.to_dict()
                if session.cancellation_event.is_set() or session.active_request is not request:
                    self._proposal.update(state="CANCELLED", reason="SESSION_CANCELLED")
                    return
                current = project_brain_context(goal_ref=session.goal_ref, goal_summary=session.goal_summary,
                    source_facts=facts, constraints=session.constraints, now_ms=int(self._now_ms()), policy=projection.policy)
                _, current_signature, _ = self._proposal_context(include_scene=include_scene, allow_observation=allow_observation, prepare_action=prepare_action)
                self._proposal["context_validation"] = {
                    "checked_at_ms": int(self._now_ms()), "current_signature": current_signature,
                    "identity_matches": current_signature == signature,
                    "projection_matches": current.projection_digest == projection.projection_digest,
                    "dropped": [item.to_dict() for item in current.dropped],
                }
                same_context = current_signature == signature and current.projection_digest == projection.projection_digest
                scope = replace(BrainIntentAdmissionScope.from_request(request,
                    authoritative_subject_refs=self._observation.authoritative_capability_refs() if allow_observation is True else ()), context_digest=(
                    request.context_digest if same_context else
                    "sha256:" + sha256((current_signature + current.projection_digest).encode()).hexdigest()))
                state = "REJECTED"
                if result.status != "COMPLETED" or result.response is None:
                    reason = result.error_code or result.status
                elif result.response.disposition != "CANDIDATE":
                    reason = "provider:" + result.response.disposition.lower()
                    if result.response.error_code:
                        reason += ":" + result.response.error_code
                    state = "NO_PROPOSAL"
                else:
                    if result.response.intent.intent_kind in {"PROPOSE_ACTION", "SELECT_SKILL"}:
                        choices = {f.ref for f in facts if f.source_schema == "learned_capability_registry_entry_v0_1"}
                        intent = result.response.intent
                        if (prepare_action is not True or intent.intent_kind != "SELECT_SKILL" or intent.subject_ref not in choices
                            or intent.candidate_ref != intent.subject_ref or intent.arguments
                            or "resident.current-scene" not in intent.evidence_refs):
                            raise ResidentBrainLifecycleError("RESIDENT_BRAIN_ACTION_SELECTION_NOT_AUTHORIZED")
                    admission = self._router.admit(request, result.response, current_scope=scope, now_ms=int(self._now_ms()))
                    self._proposal["admission"] = admission.to_dict()
                    if admission.admitted:
                        self._kernel.accept_route_ticket(session.session_id, request, admission.ticket, now_ms=int(self._now_ms()))
                        if admission.ticket.intent_kind == "SELECT_SKILL":
                            registry = self._player2_action_handoff.capability_registry
                            catalog = registry.query(LearnedCapabilityRegistryQuery.create("resident.selection.resolve",
                                allowed_admission_states=("approved",), max_results=8), ensure_current=True)
                            entry = next((m.entry for m in catalog.matches if m.entry.entry_key == admission.ticket.candidate_ref), None)
                            if entry is None:
                                raise ResidentBrainLifecycleError("P2S0_SELECTED_SKILL_IDENTITY_CHANGED")
                            path = registry.resolve_exact_entry(entry, expected_registry_revision=catalog.registry_revision, expected_root=registry.root)
                            work = self._find_work_ref(admission.ticket.route_ticket_id, work_kind="SKILL_SELECTION")
                            scene_fact = next(f for f in facts if f.ref == "resident.current-scene")
                            self._proposal["action_preparation"] = {"selected_display_name": entry.display_name,
                                "work_ref": work, "registry_revision": catalog.registry_revision,
                                "source_ref": scene_fact.payload["source_ref"],
                                "source_frame_identity": dict(binding["source"]),
                                "resident_observation_binding": dict(binding["resident_observation"]),
                                "registry_identity": {"capability_id": entry.capability_id, "entry_key": entry.entry_key,
                                    "revision": entry.revision, "admission_state": entry.admission_state},
                                "blueprint_path": str(path), "blueprint_sha256": entry.blueprint_sha256,
                                "effect_signature": entry.effect_signature, "applicability": entry.applicability,
                                "live_input_authorized": False, "execution_available": True,
                                "reason": "INDEPENDENT_USER_EXECUTION_APPROVAL_REQUIRED"}
                        if admission.ticket.intent_kind == "REQUEST_OBSERVATION" and allow_observation is True:
                            self._proposal.update(state="OBSERVING", reason=admission.reason)
                            work = self._find_work_ref(admission.ticket.route_ticket_id, work_kind="OBSERVATION_REQUEST")
                            plan = self._observation.create_plan(session_id=session.session_id, work_ref=work,
                                current_projection=current, now_ms=int(self._now_ms()))
                        else:
                            plan = None
                        if plan is None:
                            if session.status == "RUNNING":
                                self._kernel.pause(session.session_id, now_ms=int(self._now_ms()))
                            self._proposal.update(state="ACCEPTED_UNEXECUTED", reason=admission.reason,
                                task_session=session.to_dict())
                            self._state = LIFECYCLE_PAUSED
                            return
                    else:
                        reason = admission.reason
                if self._proposal["state"] != "OBSERVING":
                    self._kernel.abandon_active_turn(session.session_id, reason_ref=reason,
                        now_ms=int(self._now_ms()), request_id=request.request_id)
                    self._proposal.update(state=state, reason=reason)
                    self._state = LIFECYCLE_PAUSED
                    return
            observed = self._observation.perform_plan(plan.plan_id)
            with self._kernel.transition_lock, self._lock:
                self._proposal["observation_result"] = observed.to_dict()
                if session.cancellation_event.is_set():
                    self._proposal.update(state="CANCELLED", reason="SESSION_CANCELLED")
                    return
                _, identity, after = self._proposal_context(allow_observation=True)
                # First materialization may establish the source's initial frame
                # identity. An already-known source, task or configuration cannot
                # be replaced while consuming the admitted observation work.
                changed = (binding["task"] != after["task"] or binding["configuration"] != after["configuration"]
                    or (any(v is not None for v in binding["source"].values()) and binding["source"] != after["source"]))
                if not changed:
                    self._proposal["task_context_signature"] = identity
                self._kernel.pause(session.session_id, now_ms=int(self._now_ms()))
                self._proposal.update(state="REJECTED" if changed else ("OBSERVED" if observed.ok else "OBSERVATION_FAILED"),
                    reason="RESIDENT_BRAIN_OBSERVATION_CONTEXT_SUPERSEDED" if changed else observed.reason, task_session=session.to_dict())
                self._state = LIFECYCLE_PAUSED
        except (ValueError, RuntimeError) as exc:
            with self._kernel.transition_lock, self._lock:
                if session.cancellation_event.is_set():
                    self._proposal.update(state="CANCELLED", reason="SESSION_CANCELLED")
                    return
                if session.active_request is request:
                    self._kernel.abandon_active_turn(session.session_id, reason_ref=str(exc),
                        now_ms=int(self._now_ms()), request_id=request.request_id)
                elif session.status == "RUNNING":
                    self._kernel.pause(session.session_id, now_ms=int(self._now_ms()))
                self._proposal.update(state="REJECTED", reason=str(exc))
                self._state = LIFECYCLE_FAILED

    def _execution_recovery(self, *, registry_revision=None):
        p = self._proposal
        handoff = p.get("action_handoff", {})
        unavailable = {"available": False, "reason": "NO_SAFE_PENDING_EXECUTION_RECOVERY"}
        if (p.get("state") != "SCENE_STATE_UNAVAILABLE" or handoff.get("executed") is not False
                or handoff.get("p2s4_outcome") is not None or p.get("execution_result")):
            return unavailable
        if p.get("reason") not in {"P2S5_CAPTURE_IDLE_NO_NEW_FRAME", "P2S5_FRESH_SCENE_EMPTY",
                "P2S5_FRESH_FRAME_UNAVAILABLE", "P2S5_SCENE_FACTS_UNAVAILABLE", "P2S5_FRESH_SCENE_EXPIRED", "P2S5_FRESH_SCENE_NOT_CURRENT",
                "P2S1_SCENE_SEMANTIC_PAYLOAD_TOO_LARGE"}:
            return {**unavailable, "reason": "SOURCE_OR_SUPPLIER_FAILURE_REQUIRES_DIAGNOSIS"}
        session = self._kernel.session(p["session_id"])
        if session.cancellation_event.is_set() or session.status != "PAUSED":
            return {**unavailable, "reason": "SESSION_NOT_PAUSED_OR_CANCELLED"}
        if int(self._now_ms()) - session.created_at_ms > session.policy.max_elapsed_ms:
            return {**unavailable, "reason": "SESSION_BUDGET_EXPIRED"}
        prepared = p.get("action_preparation", {})
        work = session.outstanding_work.get(prepared.get("work_ref"))
        if work is None or work.status != "PENDING" or work.work_kind != "ACTION_PROPOSAL":
            return {**unavailable, "reason": "ORIGINAL_PENDING_WORK_UNAVAILABLE"}
        if registry_revision and registry_revision != prepared.get("registry_revision"):
            return {**unavailable, "reason": "P2S0_PLAN_REGISTRY_REVISION_CHANGED"}
        return {"available": True, "reason": "EXPLICIT_REAPPROVAL_AND_NEW_FRESH_SCENE_REQUIRED",
            "provider_turn_required": False, "automatic_retry": False}

    def _execute_selected_skill(self, *, session_id, request_id, blueprint_sha256, execution_approved, live_input):
        with self._kernel.transition_lock, self._lock:
            if execution_approved is not True:
                return {"accepted": False, "reason": "USER_EXECUTION_NOT_AUTHORIZED", "proposal": dict(self._proposal)}
            if type(live_input) is not bool:
                raise ResidentBrainLifecycleError("P2S7_USER_LIVE_PERMISSION_INVALID")
            if self._thread is not None and self._thread.is_alive():
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_SESSION_BUSY")
            prepared = self._proposal.get("action_preparation", {})
            recovering = self._proposal.get("state") == "SCENE_STATE_UNAVAILABLE"
            if recovering and not self._execution_recovery()["available"]:
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_EXECUTION_NOT_RECOVERABLE:" + self._execution_recovery()["reason"])
            if (session_id != self._session_id or request_id != self._proposal.get("request_id")
                or not prepared or blueprint_sha256 != prepared.get("blueprint_sha256")
                or (self._proposal.get("state") != "ACCEPTED_UNEXECUTED" and not recovering)):
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_SELECTION_APPROVAL_IDENTITY_MISMATCH")
            if live_input:
                self._player2_action_handoff.live_execution.execution_settings(user_live_input_authorized=True)
            _, signature, _ = self._proposal_context()
            if signature != self._proposal["task_context_signature"]:
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_CONTINUATION_CONTEXT_SUPERSEDED")
            if recovering:
                registry = self._player2_action_handoff.capability_registry
                catalog = registry.query(LearnedCapabilityRegistryQuery.create("resident.reapproval.resolve",
                    allowed_admission_states=("approved",), max_results=8), ensure_current=True)
                entry = next((m.entry for m in catalog.matches if m.entry.entry_key == prepared["registry_identity"]["entry_key"]), None)
                if catalog.registry_revision != prepared["registry_revision"] or entry is None or entry.blueprint_sha256 != blueprint_sha256:
                    raise ResidentBrainLifecycleError("P2S0_APPROVED_SKILL_IDENTITY_CHANGED")
                registry.resolve_exact_entry(entry, expected_registry_revision=catalog.registry_revision, expected_root=registry.root)
                session = self._kernel.session(session_id)
            else:
                session = self._kernel.resume(session_id, now_ms=int(self._now_ms()))
            self._kernel.approve_skill_selection(session_id, prepared["work_ref"],
                candidate_ref=prepared["registry_identity"]["entry_key"], blueprint_sha256=blueprint_sha256,
                registry_revision=prepared["registry_revision"], source_ref=prepared["source_ref"],
                source_frame_identity=prepared.get("source_frame_identity"),
                resident_observation_binding=prepared.get("resident_observation_binding"),
                renew_execution_approval=recovering, now_ms=int(self._now_ms()))
            if recovering:
                history = [*self._proposal.get("previous_execution_attempts", []),
                    {k: deepcopy(self._proposal[k]) for k in ("state", "reason", "action_handoff", "execution_authorization") if k in self._proposal}]
                self._proposal["previous_execution_attempts"] = history[-session.policy.max_turns:]
            self._proposal["execution_authorization"] = {"approved_at_ms": int(self._now_ms()),
                "request_id": request_id, "work_ref": prepared["work_ref"], "live_input": live_input,
                "reapproval": recovering}
            self._proposal.update(state="EXECUTING", reason="USER_APPROVED_ONE_CANONICAL_ATTEMPT")
            self._state = LIFECYCLE_RUNNING
            self._thread = threading.Thread(target=self._run_selected_skill,
                args=(session, prepared["work_ref"], live_input), name="resident-brain-action", daemon=True)
            self._thread.start()
            return {"accepted": True, "proposal": dict(self._proposal)}

    def _run_selected_skill(self, session, work_ref, live_input):
        try:
            # Reuse Canonical's physical idle handoff for the approval gesture;
            # this does not ignore input or retry an action. P2 still rechecks.
            if not self._player2_action_handoff.player1_activity.wait_for_idle_handoff(session.cancellation_event.wait):
                raise ResidentBrainLifecycleError("PLAYER1_IDLE_HANDOFF_CANCELLED_OR_UNAVAILABLE")
            outcome = self._player2_action_handoff.consume(self._kernel, session_id=session.session_id,
                work_ref=work_ref, execution_settings={"user_live_input_authorized": live_input})
            with self._kernel.transition_lock, self._lock:
                self._proposal["action_handoff"] = outcome.safe_dict()
                player2 = outcome.p2s4_outcome.player2_outcome if outcome.p2s4_outcome is not None else None
                turn = player2.turn if player2 is not None else None
                if turn is not None:
                    result = turn.dispatch.be5_result.to_dict()
                    result["local_execution_evidence"] = dict(turn.dispatch.be5_result.local_execution_evidence)
                    self._last_player2_action_fact = turn.dispatch.recent_action_fact
                    result["effect_verdict"] = ("CANCELLED" if session.cancellation_event.is_set() else
                        ("VERIFIED" if result["verified"] else ("REJECTED" if result["effect_known"] and not result["retry_safe"] else "EFFECT_UNKNOWN")))
                    self._proposal.update(execution_result=result, executed=True,
                        state="CANCELLED" if session.cancellation_event.is_set() else "ACTION_RESULT", reason=result["effect_verdict"])
                else:
                    self._proposal.update(state="CANCELLED" if session.cancellation_event.is_set() else outcome.status,
                        reason=outcome.reason)
                if session.status == "RUNNING":
                    self._kernel.pause(session.session_id, now_ms=int(self._now_ms()))
                self._proposal["task_session"] = session.to_dict()
                self._proposal["execution_recovery"] = self._execution_recovery()
                _, signature, _ = self._proposal_context()
                self._proposal["task_context_signature"] = signature
                self._state = LIFECYCLE_CANCELLED if session.cancellation_event.is_set() else LIFECYCLE_PAUSED
        except (ValueError, RuntimeError) as exc:
            with self._kernel.transition_lock, self._lock:
                self._proposal.update(state="CANCELLED" if session.cancellation_event.is_set() else "EXECUTION_FAILED", reason=str(exc))
                if session.status == "RUNNING":
                    self._kernel.pause(session.session_id, now_ms=int(self._now_ms()))
                self._proposal["task_session"] = session.to_dict()
                self._state = LIFECYCLE_CANCELLED if session.cancellation_event.is_set() else LIFECYCLE_PAUSED

    def memory_product_snapshot(self) -> dict[str, Any]:
        """Human-oriented read-only projection of the three existing memory organs."""

        user_snapshot = self._user_memory_store.snapshot(
            user_scope_id=DEFAULT_USER_SCOPE_ID
        )
        user_recent = []
        for raw in list(user_snapshot.facts)[-8:]:
            item = dict(raw)
            user_recent.append(
                {
                    "category": str(item.get("category", "") or ""),
                    "predicate": str(item.get("predicate", "") or ""),
                    "text": self._memory_display_text(item.get("value")),
                    "updated_at_ms": int(item.get("updated_at_ms", 0) or 0),
                }
            )

        task_state = self._task_episode_store.load()
        task_records = sorted(
            (dict(item) for item in list(task_state.get("records", []) or [])),
            key=lambda item: (int(item.get("occurred_at_ms", 0) or 0), str(item.get("episode_id", "") or "")),
            reverse=True,
        )
        task_recent = [
            {
                "summary": str(item.get("summary", "") or ""),
                "outcome": str(item.get("outcome", "") or ""),
                "event_kind": str(item.get("event_kind", "") or ""),
                "occurred_at_ms": int(item.get("occurred_at_ms", 0) or 0),
            }
            for item in task_records[:8]
        ]

        strategy_snapshot: Mapping[str, Any] = {}
        if self._strategy_memory_snapshot_supplier is not None:
            raw_strategy = self._strategy_memory_snapshot_supplier()
            if isinstance(raw_strategy, Mapping):
                strategy_snapshot = raw_strategy
        strategy_recent = []
        for index, raw in enumerate(list(strategy_snapshot.get("performance", []) or [])[:8]):
            if not isinstance(raw, Mapping):
                continue
            item = dict(raw)
            strategy_recent.append(
                {
                    "label": f"策略经验 {index + 1}",
                    "verified_episode_count": int(item.get("verified_episode_count", 0) or 0),
                    "reliability": float(item.get("reliability", 0.0) or 0.0),
                    "recent_reliability": float(item.get("recent_reliability", 0.0) or 0.0),
                    "optimization_state": str(item.get("optimization_state", "") or ""),
                }
            )

        return {
            "schema": "resident_memory_product_snapshot_v0_1",
            "available": True,
            "about_user": {
                "label": "关于我的长期记忆",
                "authority": "UserMemory",
                "count": len(user_snapshot.facts),
                "recent": user_recent,
                "write_rule": "explicit_user_review_only",
            },
            "koyori_task_experience": {
                "label": "Koyori 的任务经历",
                "authority": "EC4 BrainTaskEpisodeStore",
                "count": len(list(task_state.get("records", []) or [])),
                "recent": task_recent,
                "write_rule": "explicit_product_memory_review_only",
            },
            "strategy_experience": {
                "label": "策略经验",
                "authority": "VerifiedStrategyMemoryStore",
                "count": len(list(strategy_snapshot.get("performance", []) or [])),
                "recent": strategy_recent,
                "write_rule": "verified_or_reviewed_existing_strategy_commit_path_only",
                "chat_memory_proposal_target": False,
            },
            "three_authorities_remain_separate": True,
            "provider_memory_write_authority": False,
            "conversation_memory_write_authority": False,
        }

    def interaction_snapshot(self, *, after_sequence: int = 0) -> dict[str, Any]:
        memory_product = self.memory_product_snapshot()
        if self._interaction is None:
            return {
                "schema": "resident_brain_interaction_v0_1",
                "available": False,
                "reason": "RESIDENT_BRAIN_INTERACTION_OWNER_UNAVAILABLE",
                "latest_sequence": 0,
                "event_count": 0,
                "events": [],
                "pending_user_query": {},
                "pending_memory_review": {},
                "memory_product": memory_product,
                "memory_write_authority": False,
                "execution_authority": False,
            }
        snapshot = dict(self._interaction.snapshot(after_sequence=after_sequence))
        snapshot["memory_product"] = memory_product
        return snapshot

    def submit_user_reply(
        self,
        *,
        session_id: str,
        work_ref: str,
        event_id: str,
        reply_text: str,
    ) -> dict[str, Any]:
        with self._kernel.transition_lock:
            if self._interaction is None:
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_INTERACTION_OWNER_UNAVAILABLE")
            with self._lock:
                if self._state != LIFECYCLE_PAUSED:
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_USER_REPLY_REQUIRES_PAUSED_LIFECYCLE")
                if str(session_id or "").strip() != self._session_id:
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_USER_REPLY_SESSION_MISMATCH")
                thread = self._thread
                if thread is not None and thread.is_alive():
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_USER_REPLY_WORKER_STILL_ACTIVE")
            receipt = self._interaction.submit_user_reply(
                session_id=self._session_id,
                work_ref=work_ref,
                event_id=event_id,
                reply_text=reply_text,
                now_ms=int(self._now_ms()),
            )
            self._kernel.resume(self._session_id, now_ms=int(self._now_ms()))
            with self._lock:
                self._state = LIFECYCLE_RUNNING
                self._finished_at_ms = 0
                self._last_error = ""
                self._thread = threading.Thread(
                    target=self._run,
                    name="koyori-resident-brain-lifecycle",
                    daemon=True,
                )
                self._thread.start()
            return {
                **dict(receipt),
                "lifecycle_resumed": True,
                "same_be4_session": True,
                "new_brain_runtime_created": False,
                "automatic_execution": False,
            }

    def submit_memory_review(
        self,
        *,
        session_id: str,
        work_ref: str,
        event_id: str,
        decision: str,
        target_kind: str = "",
        review_text: str = "",
        user_scope_id: str = DEFAULT_USER_SCOPE_ID,
    ) -> dict[str, Any]:
        with self._kernel.transition_lock:
            if self._interaction is None:
                raise ResidentBrainLifecycleError("RESIDENT_BRAIN_INTERACTION_OWNER_UNAVAILABLE")
            with self._lock:
                if self._state != LIFECYCLE_PAUSED:
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_MEMORY_REVIEW_REQUIRES_PAUSED_LIFECYCLE")
                if str(session_id or "").strip() != self._session_id:
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_MEMORY_REVIEW_SESSION_MISMATCH")
                thread = self._thread
                if thread is not None and thread.is_alive():
                    raise ResidentBrainLifecycleError("RESIDENT_BRAIN_MEMORY_REVIEW_WORKER_STILL_ACTIVE")
            receipt = self._interaction.review_memory_candidate(
                session_id=self._session_id,
                work_ref=work_ref,
                event_id=event_id,
                decision=decision,
                target_kind=target_kind,
                review_text=review_text,
                user_scope_id=user_scope_id,
                now_ms=int(self._now_ms()),
            )
            self._kernel.resume(self._session_id, now_ms=int(self._now_ms()))
            with self._lock:
                self._state = LIFECYCLE_RUNNING
                self._finished_at_ms = 0
                self._last_error = ""
                self._thread = threading.Thread(
                    target=self._run,
                    name="koyori-resident-brain-lifecycle",
                    daemon=True,
                )
                self._thread.start()
            return {
                **dict(receipt),
                "lifecycle_resumed": True,
                "same_be4_session": True,
                "new_brain_runtime_created": False,
                "automatic_execution": False,
            }

    def wait(self, *, timeout_s: float = 10.0) -> bool:
        thread = self._thread
        if thread is None:
            return True
        if thread is threading.current_thread():
            return False
        thread.join(timeout=max(0.0, float(timeout_s)))
        return not thread.is_alive()

    def cancel_session(self, session_id: str, *, reason: str = "resident_brain_session_cancelled") -> bool:
        """Signal this exact session; wait()/close() separately prove quiescence."""
        with self._kernel.transition_lock:
            if not session_id or session_id != self._session_id:
                return False
            session = self._kernel.session(session_id)
            accepted = session.status not in TERMINAL_STATES
            if accepted:
                self._stop.set()
                self._kernel.cancel(session_id, now_ms=int(self._now_ms()))
                with self._lock:
                    self._state = LIFECYCLE_CANCELLED
            # Terminal cognitive work may still have a timed-out legacy owner.
            # Signal that exact owner without rewriting the session's terminal state.
        if self._provider_host is not None:
            self._provider_host.cancel_session(session_id, reason=reason)
        if self._observation is not None:
            self._observation.cancel_session(session_id, reason=reason)
        if self._tool_bus is not None:
            self._tool_bus.cancel_session(session_id, reason=reason)
        return accepted

    def close(self, *, timeout_s: float = 2.0) -> bool:
        session_id = self.session_id
        if session_id:
            self.cancel_session(session_id, reason="resident_brain_lifecycle_shutdown")
        self._stop.set()
        joined = self.wait(timeout_s=timeout_s)
        # An operation may return UNKNOWN while its legacy owner is still alive.
        # A signal/count or the orchestration thread's exit is not cleanup truth.
        workers_active = bool(
            self._provider_host is not None
            and self._provider_host.active_worker_count(session_id=session_id)
        )
        for owner in (self._observation, self._tool_bus):
            if owner is not None:
                workers_active = workers_active or bool(owner.diagnostics()["operation_lifecycle"]["active_operation_count"])
        stopped = joined and not workers_active
        with self._lock:
            if self._state in {LIFECYCLE_RUNNING, LIFECYCLE_CANCELLED}:
                self._state = LIFECYCLE_STOPPED if stopped else LIFECYCLE_FAILED
            if not stopped:
                self._last_error = "RESIDENT_BRAIN_LIFECYCLE_SHUTDOWN_TIMEOUT"
            elif self._last_error == "RESIDENT_BRAIN_LIFECYCLE_SHUTDOWN_TIMEOUT":
                self._state = LIFECYCLE_STOPPED
                self._last_error = ""
            if self._finished_at_ms <= 0:
                self._finished_at_ms = int(self._now_ms())
        return stopped

    def health(self) -> dict[str, Any]:
        with self._lock:
            state = self._state
            last_error = self._last_error
            session_id = self._session_id
            turn_ids = tuple(self._turn_ids)
            turn_session_ids = tuple(self._turn_session_ids)
            last_provider_status = self._last_provider_status
            last_provider_response = dict(self._last_provider_response)
            last_route_intent = self._last_route_intent
            request_reasoning_candidate_count = self._request_reasoning_candidate_count
            request_reasoning_capability_handle_count = self._request_reasoning_capability_handle_count
            request_reasoning_legacy_identity_count = self._request_reasoning_legacy_identity_count
            admitted_capability_handle_mediation_count = self._admitted_capability_handle_mediation_count
            observation_count = self._observation_count
            last_observation = dict(self._last_observation_result)
            last_player2_action = dict(self._last_player2_action_result)
            started_at = self._started_at_ms
            finished_at = self._finished_at_ms
            thread = self._thread
        session_payload: dict[str, Any] = {}
        if session_id:
            try:
                session_payload = self._kernel.session(session_id).to_dict()
            except Exception:
                pass
        provider_diag = self._provider_host.diagnostics() if self._provider_host is not None else {}
        observation_diag = self._observation.diagnostics() if self._observation is not None else {}
        tool_diag = self._tool_bus.diagnostics() if self._tool_bus is not None else {}
        body_diag = self._minimal_body.diagnostics() if self._minimal_body is not None else {}
        controlled_diag = self._controlled_workspace.diagnostics() if self._controlled_workspace is not None else {}
        player2_diag = (
            self._player2_action_handoff.diagnostics()
            if self._player2_action_handoff is not None
            else {}
        )
        interaction_diag = (
            self._interaction.diagnostics()
            if self._interaction is not None
            else {"available": False, "event_count": 0}
        )
        return {
            "schema": RESIDENT_BRAIN_LIFECYCLE_SCHEMA,
            "contract": RESIDENT_BRAIN_LIFECYCLE_CONTRACT,
            "enabled": self.enabled,
            "state": state,
            "last_error": last_error,
            "started_at_ms": started_at,
            "finished_at_ms": finished_at,
            "session_id": session_id,
            "session": session_payload,
            "provider_id": self._config.provider_id,
            "model_id": self._config.model_id,
            "provider_status": last_provider_status,
            "last_provider_response": last_provider_response,
            "last_route_intent": last_route_intent,
            "request_reasoning_candidate_count": int(request_reasoning_candidate_count),
            "request_reasoning_capability_handle_count": int(request_reasoning_capability_handle_count),
            "request_reasoning_legacy_identity_count": int(request_reasoning_legacy_identity_count),
            "admitted_capability_handle_mediation_count": int(admitted_capability_handle_mediation_count),
            "request_reasoning_handle_mediation_complete": bool(
                request_reasoning_candidate_count > 0
                and request_reasoning_capability_handle_count == request_reasoning_candidate_count
                and admitted_capability_handle_mediation_count == request_reasoning_candidate_count
                and request_reasoning_legacy_identity_count == 0
            ),
            "turn_count": len(turn_ids),
            "turn_ids": list(turn_ids),
            "turn_session_ids": list(turn_session_ids),
            "same_be4_session_across_turns": bool(turn_session_ids) and len(set(turn_session_ids)) == 1 and turn_session_ids[0] == session_id,
            "wake_reentry_session": bool(self._wake_reentry_session),
            "wake_reentry_event_id": str(self._wake_reentry_context.get("event_id", "") or ""),
            "wake_reentry_event_cursor": int(self._wake_reentry_context.get("event_cursor", 0) or 0),
            "wake_reentry_unknown_effect": bool(self._wake_reentry_context.get("unknown_effect", False)),
            "wake_reentry_revalidation_digest": str(self._wake_reentry_context.get("revalidation_digest", "") or ""),
            "fresh_session_created": bool(self._wake_reentry_session and self._session_id),
            "old_session_restored": False,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "next_brain_turn_after_observation": bool(observation_count >= 1 and len(turn_ids) >= 2),
            "observation_count": observation_count,
            "last_observation_result": last_observation,
            "retired_session_count": int(self._retired_session_count),
            "last_retired_session": dict(self._last_retired_session),
            "kernel_retention": self._kernel.diagnostics(),
            "last_player2_action_result": last_player2_action,
            "player2_action_handoff": player2_diag,
            "player2_action_handoff_present": self._player2_action_handoff is not None,
            "player2_action_route_consumed": bool(last_player2_action),
            "interaction": interaction_diag,
            "interaction_owner_present": self._interaction is not None,
            "respond_route_consumable": self._interaction is not None,
            "ask_user_route_consumable": self._interaction is not None,
            "propose_memory_route_consumable": self._interaction is not None,
            "worker_thread_alive": bool(thread is not None and thread.is_alive()),
            "provider": provider_diag,
            "active_perception": observation_diag,
            "tool_capability_bus": tool_diag,
            "minimal_body": body_diag,
            "minimal_body_materialized": self._minimal_body is not None,
            "controlled_workspace": controlled_diag,
            "controlled_workspace_materialized": self._controlled_workspace is not None,
            "controlled_workspace_enabled": bool(controlled_diag.get("enabled", False)),
            "read_only_tool_capability_count": int(body_diag.get("capability_count", 0) or 0),
            "controlled_workspace_capability_count": 5 if bool(controlled_diag.get("enabled", False)) else 0,
            "controlled_side_effect_capability_count": 2 if bool(controlled_diag.get("enabled", False)) else 0,
            "controlled_readonly_capability_count": 3 if bool(controlled_diag.get("enabled", False)) else 0,
            "normal_resident_product_owner": True,
            "validation_owned_lifetime": False,
            "background_scheduler_present": False,
            "hidden_scheduler_present": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "tool_dispatch_authority": False,
            "read_only_tool_dispatch_present": self._tool_bus is not None,
            "side_effecting_tool_authority": False,
            "controlled_side_effect_request_surface_present": bool(controlled_diag.get("enabled", False)),
            "controlled_side_effects_require_canonical_runner": bool(controlled_diag.get("enabled", False)),
            "memory_write_authority": False,
            "network_authority": False,
            "automatic_restart_resume": False,
            "unsupported_routes_fail_closed": True,
            "terminal": state in LIFECYCLE_TERMINAL,
        }


__all__ = [
    "RESIDENT_BRAIN_LIFECYCLE_SCHEMA",
    "RESIDENT_BRAIN_LIFECYCLE_CONFIG_SCHEMA",
    "RESIDENT_BRAIN_LIFECYCLE_CONTRACT",
    "DEFAULT_CONFIG_RELATIVE_PATH",
    "DEFAULT_OBSERVATION_BINDING_ID",
    "DEFAULT_OBSERVATION_CAPABILITY_REF",
    "ResidentBrainLifecycleError",
    "ResidentBrainLifecycleConfig",
    "ResidentBrainLifecycleService",
]
