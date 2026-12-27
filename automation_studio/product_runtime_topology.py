from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import threading
from typing import Any, Mapping

PRODUCT_RUNTIME_TOPOLOGY_SCHEMA = "product_runtime_topology_v0_1"
PRODUCT_RUNTIME_TOPOLOGY_CONTRACT = (
    "canonical_readonly_runtime_topology_freshness_projection_v0_1"
)

TOPOLOGY_STATUS_PLANNED = "planned"
TOPOLOGY_STATUS_MATERIALIZING = "materializing"
TOPOLOGY_STATUS_READY = "ready"
TOPOLOGY_STATUS_ACTIVE = "active"
TOPOLOGY_STATUS_COMPLETED = "completed"
TOPOLOGY_STATUS_CANCELLED = "cancelled"
TOPOLOGY_STATUS_FAILED = "failed"
TOPOLOGY_STATUS_UNAVAILABLE = "unavailable"
TOPOLOGY_STATUS_UNKNOWN = "unknown"

FRESHNESS_FRESH = "fresh"
FRESHNESS_STALE = "stale"
FRESHNESS_UNKNOWN = "unknown"
FRESHNESS_NOT_APPLICABLE = "not_applicable"

FrozenValue = Any


def _utc_timestamp_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _freeze(value: Any) -> FrozenValue:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return tuple(
            (str(key), _freeze(item))
            for key, item in sorted(value.items(), key=lambda row: str(row[0]))
        )
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_freeze(item) for item in value]
        if isinstance(value, (set, frozenset)):
            return tuple(sorted(items, key=repr))
        return tuple(items)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _freeze(to_dict())
        except Exception:
            return repr(value)
    return repr(value)


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "")


def _integer(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def _number(value: Any) -> float | None:
    try:
        numeric = float(value)
    except Exception:
        return None
    return max(0.0, numeric)


@dataclass(frozen=True)
class RuntimeTopologyGeneration:
    source_generation: int = 0
    backend_generation: int = 0
    device_generation: int = 0
    window_generation: int = 0
    materialization_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_generation": self.source_generation,
            "backend_generation": self.backend_generation,
            "device_generation": self.device_generation,
            "window_generation": self.window_generation,
            "materialization_id": self.materialization_id,
        }


@dataclass(frozen=True)
class RuntimeFreshnessRecord:
    subject_id: str
    status: str
    observed_at: str
    source_timestamp: str = ""
    frame_id: str = ""
    age_ms: float | None = None
    max_age_ms: float | None = None
    generation: RuntimeTopologyGeneration = RuntimeTopologyGeneration()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject_id": self.subject_id,
            "status": self.status,
            "observed_at": self.observed_at,
            "source_timestamp": self.source_timestamp,
            "frame_id": self.frame_id,
            "age_ms": self.age_ms,
            "max_age_ms": self.max_age_ms,
            "generation": self.generation.to_dict(),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class RuntimeTopologyNode:
    node_id: str
    kind: str
    status: str
    label: str
    identity: str = ""
    parent_id: str = ""
    freshness_subject_id: str = ""
    details: tuple[tuple[str, FrozenValue], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "kind": self.kind,
            "status": self.status,
            "label": self.label,
            "identity": self.identity,
            "parent_id": self.parent_id,
            "freshness_subject_id": self.freshness_subject_id,
            "details": {key: value for key, value in self.details},
        }


@dataclass(frozen=True)
class RuntimeTopologyEdge:
    edge_id: str
    source_id: str
    target_id: str
    relation: str
    status: str = TOPOLOGY_STATUS_ACTIVE
    details: tuple[tuple[str, FrozenValue], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation": self.relation,
            "status": self.status,
            "details": {key: value for key, value in self.details},
        }


@dataclass(frozen=True)
class ProductRuntimeTopology:
    schema: str
    contract: str
    revision: int
    run_id: str
    observed_at: str
    terminal: bool
    nodes: tuple[RuntimeTopologyNode, ...]
    edges: tuple[RuntimeTopologyEdge, ...]
    freshness: tuple[RuntimeFreshnessRecord, ...]
    generation_consistent: bool
    stale_subject_count: int
    unknown_subject_count: int
    active_frame_lease_count: int
    input_ownership_clean: bool | None
    source_fact_count: int
    rejected_source_fact_count: int

    def node(self, node_id: str) -> RuntimeTopologyNode | None:
        return next((item for item in self.nodes if item.node_id == node_id), None)

    def freshness_for(self, subject_id: str) -> RuntimeFreshnessRecord | None:
        return next((item for item in self.freshness if item.subject_id == subject_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "revision": self.revision,
            "run_id": self.run_id,
            "observed_at": self.observed_at,
            "terminal": self.terminal,
            "nodes": [item.to_dict() for item in self.nodes],
            "edges": [item.to_dict() for item in self.edges],
            "freshness": [item.to_dict() for item in self.freshness],
            "generation_consistent": self.generation_consistent,
            "stale_subject_count": self.stale_subject_count,
            "unknown_subject_count": self.unknown_subject_count,
            "active_frame_lease_count": self.active_frame_lease_count,
            "input_ownership_clean": self.input_ownership_clean,
            "source_fact_count": self.source_fact_count,
            "rejected_source_fact_count": self.rejected_source_fact_count,
        }


def empty_product_runtime_topology(run_id: str) -> ProductRuntimeTopology:
    return ProductRuntimeTopology(
        schema=PRODUCT_RUNTIME_TOPOLOGY_SCHEMA,
        contract=PRODUCT_RUNTIME_TOPOLOGY_CONTRACT,
        revision=0,
        run_id=str(run_id),
        observed_at=_utc_timestamp_ms(),
        terminal=False,
        nodes=(),
        edges=(),
        freshness=(),
        generation_consistent=True,
        stale_subject_count=0,
        unknown_subject_count=0,
        active_frame_lease_count=0,
        input_ownership_clean=None,
        source_fact_count=0,
        rejected_source_fact_count=0,
    )


class ProductRuntimeTopologyBuilder:
    """Read-only projection of existing product-host, Runner and diagnostic facts.

    The builder owns no RuntimePlan, Runner, RunControl, provider, Controller,
    FrameLease or InputOwnership object. It only normalizes immutable facts.
    """

    def __init__(self, *, run_id: str) -> None:
        self.run_id = str(run_id)
        self._lock = threading.RLock()
        self._revision = 0
        self._source_fact_count = 0
        self._rejected_source_fact_count = 0
        self._terminal = False
        self._nodes: dict[str, RuntimeTopologyNode] = {}
        self._edges: dict[str, RuntimeTopologyEdge] = {}
        self._freshness: dict[str, RuntimeFreshnessRecord] = {}
        self._generation_consistent = True
        self._active_frame_lease_count = 0
        self._input_ownership_clean: bool | None = None
        self._install_base_chain()

    def _install_base_chain(self) -> None:
        self._upsert_node("canonical_product_service", "product_service", TOPOLOGY_STATUS_ACTIVE, "Canonical Product Run Service")
        self._upsert_node("standard_compiler", "compiler", TOPOLOGY_STATUS_PLANNED, "Standard Blueprint Compiler")
        self._upsert_node("runtime_plan", "runtime_plan", TOPOLOGY_STATUS_PLANNED, "RuntimePlan")
        self._upsert_node("product_host", "product_host", TOPOLOGY_STATUS_PLANNED, "Blueprint Product Host")
        self._upsert_node("unique_runner", "runner", TOPOLOGY_STATUS_PLANNED, "Unique RuntimePlan Runner")
        self._upsert_edge("product_service_compiles", "canonical_product_service", "standard_compiler", "compiles_with")
        self._upsert_edge("compiler_produces_plan", "standard_compiler", "runtime_plan", "produces")
        self._upsert_edge("product_service_delegates", "canonical_product_service", "product_host", "delegates_to")
        self._upsert_edge("product_host_executes", "product_host", "unique_runner", "executes_with")

    def _bump(self) -> None:
        self._revision += 1
        self._source_fact_count += 1

    def _upsert_node(
        self,
        node_id: str,
        kind: str,
        status: str,
        label: str,
        *,
        identity: str = "",
        parent_id: str = "",
        freshness_subject_id: str = "",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        current = self._nodes.get(node_id)
        merged = dict(current.details) if current is not None else {}
        merged.update(dict(details or {}))
        self._nodes[node_id] = RuntimeTopologyNode(
            node_id=str(node_id),
            kind=str(kind or (current.kind if current else "unknown")),
            status=str(status or (current.status if current else TOPOLOGY_STATUS_UNKNOWN)),
            label=str(label or (current.label if current else node_id)),
            identity=str(identity or (current.identity if current else "")),
            parent_id=str(parent_id or (current.parent_id if current else "")),
            freshness_subject_id=str(
                freshness_subject_id or (current.freshness_subject_id if current else "")
            ),
            details=_freeze(merged),
        )

    def _upsert_edge(
        self,
        edge_id: str,
        source_id: str,
        target_id: str,
        relation: str,
        *,
        status: str = TOPOLOGY_STATUS_ACTIVE,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        current = self._edges.get(edge_id)
        merged = dict(current.details) if current is not None else {}
        merged.update(dict(details or {}))
        self._edges[edge_id] = RuntimeTopologyEdge(
            edge_id=str(edge_id),
            source_id=str(source_id),
            target_id=str(target_id),
            relation=str(relation),
            status=str(status),
            details=_freeze(merged),
        )

    def _set_freshness(
        self,
        subject_id: str,
        *,
        status: str,
        source_timestamp: str = "",
        frame_id: str = "",
        age_ms: float | None = None,
        max_age_ms: float | None = None,
        generation: RuntimeTopologyGeneration | None = None,
        reason: str = "",
    ) -> None:
        self._freshness[str(subject_id)] = RuntimeFreshnessRecord(
            subject_id=str(subject_id),
            status=str(status),
            observed_at=_utc_timestamp_ms(),
            source_timestamp=str(source_timestamp or ""),
            frame_id=str(frame_id or ""),
            age_ms=age_ms,
            max_age_ms=max_age_ms,
            generation=generation or RuntimeTopologyGeneration(),
            reason=str(reason or ""),
        )

    def set_compiled_identity(
        self,
        *,
        blueprint_identity: str,
        plan_identity: str,
        project_name: str,
        entry_node: str,
    ) -> None:
        with self._lock:
            if self._terminal:
                self._rejected_source_fact_count += 1
                return
            self._upsert_node(
                "runtime_plan",
                "runtime_plan",
                TOPOLOGY_STATUS_READY,
                project_name or "RuntimePlan",
                identity=plan_identity,
                details={"blueprint_identity": blueprint_identity, "entry_node": entry_node},
            )
            self._bump()

    def record_phase(self, *, event: str, phase: str, status: str, detail: str = "") -> None:
        with self._lock:
            if self._terminal:
                self._rejected_source_fact_count += 1
                return
            if phase == "compile":
                mapped = {
                    "active": TOPOLOGY_STATUS_ACTIVE,
                    "completed": TOPOLOGY_STATUS_COMPLETED,
                    "failed": TOPOLOGY_STATUS_FAILED,
                }.get(status, TOPOLOGY_STATUS_UNKNOWN)
                self._upsert_node("standard_compiler", "compiler", mapped, "Standard Blueprint Compiler", details={"event": event, "detail": detail})
            elif phase == "materialization":
                mapped = {
                    "active": TOPOLOGY_STATUS_MATERIALIZING,
                    "completed": TOPOLOGY_STATUS_READY,
                    "failed": TOPOLOGY_STATUS_FAILED,
                }.get(status, TOPOLOGY_STATUS_UNKNOWN)
                self._upsert_node("product_host", "product_host", mapped, "Blueprint Product Host", details={"event": event, "detail": detail})
            elif phase == "runner":
                mapped = {
                    "active": TOPOLOGY_STATUS_ACTIVE,
                    "completed": TOPOLOGY_STATUS_COMPLETED,
                    "failed": TOPOLOGY_STATUS_FAILED,
                }.get(status, TOPOLOGY_STATUS_UNKNOWN)
                self._upsert_node("unique_runner", "runner", mapped, "Unique RuntimePlan Runner", details={"event": event, "detail": detail})
            self._bump()

    def record_control_event(self, payload: Mapping[str, Any]) -> None:
        with self._lock:
            if self._terminal:
                self._rejected_source_fact_count += 1
                return
            event = _text(payload.get("event"))
            state = _text(payload.get("state"))
            status = TOPOLOGY_STATUS_ACTIVE
            if event == "finished":
                status = TOPOLOGY_STATUS_COMPLETED if state == "completed" else (
                    TOPOLOGY_STATUS_CANCELLED if state in {"cancelled", "stopped"} else TOPOLOGY_STATUS_FAILED
                )
            self._upsert_node("run_control", "run_control", status, "RunControl", details={"event": event, "state": state})
            self._upsert_edge("runner_controlled_by", "run_control", "unique_runner", "controls")
            self._bump()

    def record_runtime_event(self, payload: Mapping[str, Any]) -> None:
        with self._lock:
            if self._terminal:
                self._rejected_source_fact_count += 1
                return
            if _text(payload.get("run_id")) not in {"", self.run_id}:
                self._rejected_source_fact_count += 1
                return
            event = _text(payload.get("event"))
            state = _text(payload.get("state"))
            handled = True
            if event == "run_started":
                self._upsert_node("unique_runner", "runner", TOPOLOGY_STATUS_ACTIVE, "Unique RuntimePlan Runner")
            elif event == "run_finished":
                status = TOPOLOGY_STATUS_COMPLETED if state == "completed" else (
                    TOPOLOGY_STATUS_CANCELLED if state in {"cancelled", "stopped"} else TOPOLOGY_STATUS_FAILED
                )
                self._upsert_node("unique_runner", "runner", status, "Unique RuntimePlan Runner", details={"state": state, "detail": _text(payload.get("detail"))})
            elif event == "scene_state_source_observed":
                source_id = _text(payload.get("source_id")) or "scene_state_provider"
                provider_id = f"scene_state_provider:{source_id}"
                frame_id = _text(payload.get("frame_id"))
                fresh = payload.get("fresh") is True
                self._upsert_node(provider_id, "scene_state_provider", TOPOLOGY_STATUS_ACTIVE, source_id, identity=source_id)
                self._upsert_node("scene_state", "scene_state", TOPOLOGY_STATUS_ACTIVE, "SceneState", freshness_subject_id="scene_state")
                self._upsert_edge(f"runner_requests:{provider_id}", "unique_runner", provider_id, "requests_state_from")
                self._upsert_edge(f"provider_projects:{provider_id}", provider_id, "scene_state", "projects_to")
                self._set_freshness(
                    "scene_state",
                    status=(FRESHNESS_FRESH if fresh else FRESHNESS_STALE),
                    frame_id=frame_id,
                    reason=("runner_observed_fresh_scene_state" if fresh else "runner_observed_stale_scene_state"),
                )
            elif event in {"controller_task_started", "controller_task_finished", "controller_event"}:
                raw_id = _text(payload.get("node_id")) or _text(payload.get("controller_kind")) or "controller"
                node_id = f"controller:{raw_id}"
                outcome = _text(payload.get("outcome"))
                status = TOPOLOGY_STATUS_ACTIVE
                if event == "controller_task_finished":
                    status = TOPOLOGY_STATUS_COMPLETED if outcome in {"success", "completed"} else (
                        TOPOLOGY_STATUS_CANCELLED if outcome == "cancelled" else TOPOLOGY_STATUS_FAILED
                    )
                self._upsert_node(
                    node_id,
                    "controller",
                    status,
                    _text(payload.get("controller_kind")) or raw_id,
                    identity=raw_id,
                    details={"event": event, "outcome": outcome, "detail": _text(payload.get("detail"))},
                )
                self._upsert_edge(f"runner_manages:{node_id}", "unique_runner", node_id, "manages")
            elif event in {"active_goal_dispatch_started", "active_goal_dispatch_resolved"}:
                envelope = _mapping(payload.get("dispatch_envelope"))
                executor_ref = _text(envelope.get("executor_ref")) or _text(payload.get("executor_ref"))
                dispatch_id = _text(envelope.get("dispatch_id")) or _text(payload.get("node_id"))
                if dispatch_id:
                    node_id = f"dispatch:{dispatch_id}"
                    status = TOPOLOGY_STATUS_ACTIVE if event.endswith("started") else (
                        TOPOLOGY_STATUS_COMPLETED if _text(payload.get("outcome")) in {"success", "completed"} else TOPOLOGY_STATUS_FAILED
                    )
                    self._upsert_node(node_id, "goal_dispatch", status, executor_ref or dispatch_id, identity=dispatch_id, details={"executor_ref": executor_ref})
                    self._upsert_edge(f"runner_dispatches:{node_id}", "unique_runner", node_id, "dispatches")
            elif event in {"inflight_task_input_ownership_released", "inflight_task_emergency_release"}:
                clean = _text(payload.get("outcome")) in {"released", "success", "clean"}
                self._input_ownership_clean = clean
                self._upsert_node(
                    "input_ownership",
                    "input_ownership",
                    TOPOLOGY_STATUS_COMPLETED if clean else TOPOLOGY_STATUS_FAILED,
                    "InputOwnership",
                    details={"event": event, "outcome": _text(payload.get("outcome")), "detail": _text(payload.get("detail"))},
                )
                task = _mapping(payload.get("task_identity"))
                task_id = _text(task.get("task_id"))
                source_id = f"controller:{task_id}" if task_id else "unique_runner"
                self._upsert_edge(f"input_ownership:{source_id}", source_id, "input_ownership", "releases")
            elif event == "detection_event":
                self._upsert_node("detection_bus", "detection_bus", TOPOLOGY_STATUS_ACTIVE, "DetectionBus")
                self._upsert_edge("runner_observes_detection_bus", "detection_bus", "unique_runner", "publishes_to")
            elif event == "perception_cycle_telemetry":
                correlation = _mapping(payload.get("correlation"))
                frame_id = _text(correlation.get("frame_id")) or _text(payload.get("frame_id"))
                generation = RuntimeTopologyGeneration(
                    source_generation=_integer(correlation.get("source_generation")),
                    backend_generation=_integer(correlation.get("backend_generation")),
                    device_generation=_integer(correlation.get("device_generation")),
                    window_generation=_integer(correlation.get("window_generation")),
                    materialization_id=_text(correlation.get("materialization_id")),
                )
                age_metrics = _mapping(payload.get("age_metrics_ms"))
                age_ms = _number(age_metrics.get("frame_age_ms"))
                self._set_freshness(
                    "perception_cycle",
                    status=FRESHNESS_FRESH,
                    frame_id=frame_id,
                    age_ms=age_ms,
                    generation=generation,
                    reason="bounded_perception_cycle_telemetry",
                )
            else:
                handled = False
            if handled:
                self._bump()

    def _project_capture(self, capture_product: Mapping[str, Any]) -> None:
        binding = _mapping(capture_product.get("binding"))
        provider = _mapping(capture_product.get("provider"))
        perception = _mapping(capture_product.get("perception"))
        capture = _mapping(perception.get("capture"))
        bus = _mapping(capture.get("bus_stats"))
        manifest = _mapping(bus.get("latest_manifest"))
        source_id = _text(provider.get("capture_source_id")) or "capture_source"
        backend_id = _text(provider.get("provider_id")) or _text(capture.get("backend_id")) or "capture_backend"
        materialization_id = _text(provider.get("materialization_id")) or _text(capture.get("materialization_id"))
        generation = RuntimeTopologyGeneration(
            source_generation=_integer(capture.get("source_generation", provider.get("source_generation"))),
            backend_generation=_integer(capture.get("backend_generation", provider.get("backend_generation"))),
            device_generation=_integer(capture.get("device_generation")),
            window_generation=_integer(capture.get("window_generation", provider.get("window_generation"))),
            materialization_id=materialization_id,
        )
        manifest_generation = RuntimeTopologyGeneration(
            source_generation=_integer(manifest.get("source_generation")),
            backend_generation=_integer(manifest.get("backend_generation")),
            device_generation=_integer(manifest.get("device_generation")),
            window_generation=_integer(manifest.get("window_generation")),
            materialization_id=_text(manifest.get("materialization_id")),
        )
        if manifest:
            for field in ("source_generation", "backend_generation", "device_generation", "window_generation"):
                expected = getattr(generation, field)
                observed = getattr(manifest_generation, field)
                if expected and observed and expected != observed:
                    self._generation_consistent = False
            if generation.materialization_id and manifest_generation.materialization_id and generation.materialization_id != manifest_generation.materialization_id:
                self._generation_consistent = False
        source_node = f"capture_source:{source_id}"
        backend_node = f"capture_backend:{backend_id}"
        frame_bus_node = f"frame_bus:{materialization_id or self.run_id}"
        lease_node = f"frame_lease:{materialization_id or self.run_id}"
        self._upsert_node(source_node, "capture_source", TOPOLOGY_STATUS_COMPLETED, source_id, identity=source_id, details={"source_kind": provider.get("source_kind"), "window_binding_id": provider.get("window_binding_id"), "coordinate_space": binding.get("coordinate_space")})
        self._upsert_node(backend_node, "capture_backend", TOPOLOGY_STATUS_COMPLETED, backend_id, identity=backend_id, details={"real_capture": provider.get("real_capture"), "readonly_capture": provider.get("readonly_capture"), "fallback_used": provider.get("fallback_used")})
        self._upsert_node(frame_bus_node, "frame_bus", TOPOLOGY_STATUS_COMPLETED, "Latest-only FrameBus", identity=materialization_id, freshness_subject_id="latest_frame", details={"publish_count": bus.get("publish_count"), "accepted_count": bus.get("accepted_count"), "dropped_frames": bus.get("dropped_frames"), "coordinate_space": bus.get("coordinate_space")})
        active_leases = _integer(capture.get("active_lease_count", perception.get("active_lease_count")))
        self._active_frame_lease_count = active_leases
        self._upsert_node(lease_node, "frame_lease", TOPOLOGY_STATUS_COMPLETED if active_leases == 0 else TOPOLOGY_STATUS_ACTIVE, "FrameLease", identity=materialization_id, details={"active_lease_count": active_leases, "lease_acquire_count": capture.get("lease_acquire_count"), "lease_release_count": capture.get("lease_release_count"), "lease_invalidation_count": capture.get("lease_invalidation_count")})
        self._upsert_edge(f"source_backend:{source_node}", source_node, backend_node, "materializes")
        self._upsert_edge(f"backend_framebus:{backend_node}", backend_node, frame_bus_node, "publishes_frames_to")
        self._upsert_edge(f"framebus_lease:{frame_bus_node}", frame_bus_node, lease_node, "leases_frames_through")
        max_age_ms = _number(bus.get("max_age_ms"))
        age_ms = _number(manifest.get("frame_age_ms"))
        frame_id = _text(manifest.get("frame_id", capture.get("frame_id")))
        fresh = bool(manifest) and (max_age_ms is None or age_ms is None or age_ms <= max_age_ms) and self._generation_consistent
        self._set_freshness(
            "latest_frame",
            status=(FRESHNESS_FRESH if fresh else (FRESHNESS_STALE if manifest else FRESHNESS_UNKNOWN)),
            frame_id=frame_id,
            age_ms=age_ms,
            max_age_ms=max_age_ms,
            generation=(manifest_generation if manifest else generation),
            reason=("latest_frame_within_age_and_generation" if fresh else "latest_frame_missing_stale_or_generation_mismatch"),
        )
        self._project_perception(perception, frame_bus_node, lease_node, generation)

    def _project_perception(
        self,
        perception: Mapping[str, Any],
        frame_bus_node: str,
        lease_node: str,
        generation: RuntimeTopologyGeneration,
    ) -> None:
        profile = _mapping(perception.get("profile"))
        profile_id = _text(profile.get("profile_id")) or _text(profile.get("source_id")) or "observer_profile"
        registry_node = f"observer_registry:{profile_id}"
        detection_node = "detection_bus"
        resolver_profile = _mapping(perception.get("evidence_resolution_profile"))
        resolver_id = _text(resolver_profile.get("profile_id")) or "evidence_resolver"
        resolver_node = f"evidence_resolver:{resolver_id}"
        evidence_node = "resolved_evidence"
        scene_node = "scene_state"
        self._upsert_node(registry_node, "observer_registry", TOPOLOGY_STATUS_COMPLETED, profile_id, identity=profile_id)
        self._upsert_node(detection_node, "detection_bus", TOPOLOGY_STATUS_COMPLETED, "DetectionBus")
        self._upsert_node(resolver_node, "evidence_resolver", TOPOLOGY_STATUS_COMPLETED, resolver_id, identity=resolver_id)
        self._upsert_node(evidence_node, "resolved_evidence", TOPOLOGY_STATUS_COMPLETED, "ResolvedEvidence", freshness_subject_id="resolved_evidence")
        self._upsert_node(scene_node, "scene_state", TOPOLOGY_STATUS_COMPLETED, "SceneState", freshness_subject_id="scene_state")
        self._upsert_edge(f"framebus_observers:{registry_node}", frame_bus_node, registry_node, "provides_shared_frame_to")
        self._upsert_edge("observers_detection_bus", registry_node, detection_node, "publishes_to")
        self._upsert_edge(f"detection_resolver:{resolver_node}", detection_node, resolver_node, "resolved_by")
        self._upsert_edge(f"resolver_evidence:{resolver_node}", resolver_node, evidence_node, "produces")
        self._upsert_edge("evidence_scene_state", evidence_node, scene_node, "projects_to")
        self._upsert_edge(f"lease_observers:{lease_node}", lease_node, registry_node, "shared_by")
        for observer in list(profile.get("observers", []) or []):
            if not isinstance(observer, Mapping):
                continue
            observer_id = _text(observer.get("observer_id")) or "observer"
            node_id = f"observer:{observer_id}"
            observer_type = _text(observer.get("observer_type"))
            self._upsert_node(node_id, "observer", TOPOLOGY_STATUS_COMPLETED, observer_id, identity=observer_id, parent_id=registry_node, freshness_subject_id=f"observer:{observer_id}", details={"observer_type": observer_type, "enabled": observer.get("enabled")})
            self._upsert_edge(f"registry_observer:{observer_id}", registry_node, node_id, "contains")
            self._upsert_edge(f"observer_detection:{observer_id}", node_id, detection_node, "publishes_to")
        last_cycle = _mapping(perception.get("last_cycle"))
        last_scene = _mapping(perception.get("last_scene_state"))
        cycle_frame = _text(last_cycle.get("frame_id"))
        if not cycle_frame:
            cycle_frame = _text(_mapping(last_cycle.get("capture_event")).get("frame_id"))
        scene_frame = _text(last_scene.get("frame_id"))
        scene_fresh = last_scene.get("fresh") is True
        resolved = list(last_cycle.get("resolved_evidence", []) or [])
        published = list(last_cycle.get("published", []) or [])
        resolved_fresh = bool(resolved) or bool(published)
        self._set_freshness("resolved_evidence", status=(FRESHNESS_FRESH if resolved_fresh else FRESHNESS_UNKNOWN), frame_id=cycle_frame, generation=generation, reason=("resolved_evidence_committed_for_latest_cycle" if resolved_fresh else "no_committed_resolved_evidence"))
        self._set_freshness("scene_state", status=(FRESHNESS_FRESH if scene_fresh else (FRESHNESS_STALE if last_scene else FRESHNESS_UNKNOWN)), frame_id=scene_frame, max_age_ms=_number(profile.get("state_ttl_ms")), generation=generation, reason=("scene_state_marked_fresh" if scene_fresh else "scene_state_missing_or_not_fresh"))
        for observer in list(profile.get("observers", []) or []):
            if isinstance(observer, Mapping):
                observer_id = _text(observer.get("observer_id")) or "observer"
                self._set_freshness(f"observer:{observer_id}", status=(FRESHNESS_FRESH if cycle_frame else FRESHNESS_UNKNOWN), frame_id=cycle_frame, max_age_ms=_number(profile.get("frame_max_age_ms")), generation=generation, reason=("observer_consumed_shared_latest_frame" if cycle_frame else "observer_frame_unknown"))

    def _project_model(self, model: Mapping[str, Any]) -> None:
        if not model:
            return
        resource_id = _text(model.get("model_resource_id")) or "model_resource"
        observer_id = _text(model.get("observer_id"))
        node_id = f"model_resource:{resource_id}"
        self._upsert_node(node_id, "model_resource", TOPOLOGY_STATUS_COMPLETED, resource_id, identity=resource_id, details={"loaded_once_before_runner": model.get("loaded_once_before_runner"), "inference_count": model.get("inference_count"), "positive_count": model.get("positive_count"), "runtime_registry_frozen": model.get("runtime_registry_frozen"), "automatic_model_selection": model.get("automatic_model_selection"), "automatic_model_replacement": model.get("automatic_model_replacement")})
        if observer_id:
            observer_node = f"observer:{observer_id}"
            self._upsert_node(observer_node, "observer", TOPOLOGY_STATUS_COMPLETED, observer_id, identity=observer_id)
            self._upsert_edge(f"model_observer:{resource_id}", node_id, observer_node, "bound_to")

    def _project_input(self, input_product: Mapping[str, Any]) -> None:
        if not input_product:
            return
        clean = input_product.get("input_clean") is True
        self._input_ownership_clean = clean
        self._upsert_node("input_ownership", "input_ownership", TOPOLOGY_STATUS_COMPLETED if clean else TOPOLOGY_STATUS_FAILED, "InputOwnership", details={"mode": input_product.get("mode"), "real_input": input_product.get("real_input"), "dry_run": input_product.get("dry_run"), "input_clean": input_product.get("input_clean"), "receipt_count": input_product.get("receipt_count")})
        self._upsert_edge("runner_input_ownership", "unique_runner", "input_ownership", "uses")

    def _project_controllers(self, controller_product: Mapping[str, Any], runtime_result: Mapping[str, Any]) -> None:
        if controller_product:
            catalog_node = "controller_registry"
            self._upsert_node(catalog_node, "controller_registry", TOPOLOGY_STATUS_COMPLETED, "Controller Registry", details={"profile_ids": controller_product.get("profile_ids"), "executor_refs": controller_product.get("executor_refs"), "binding_count": controller_product.get("binding_count"), "registry_frozen": controller_product.get("registry_frozen")})
            self._upsert_edge("runner_controller_registry", "unique_runner", catalog_node, "dispatches_through")
        task_results = _mapping(runtime_result.get("controller_task_results"))
        for task_id, raw in task_results.items():
            record = _mapping(raw)
            controller_result = _mapping(record.get("controller_result"))
            controller_id = _text(controller_result.get("controller_id")) or str(task_id)
            outcome = _text(record.get("outcome"))
            status = TOPOLOGY_STATUS_COMPLETED if outcome in {"success", "completed"} else (TOPOLOGY_STATUS_CANCELLED if outcome == "cancelled" else TOPOLOGY_STATUS_FAILED)
            node_id = f"controller:{task_id}"
            self._upsert_node(node_id, "controller", status, _text(controller_result.get("controller_kind")) or controller_id, identity=controller_id, parent_id="controller_registry", details={"outcome": outcome, "reason": controller_result.get("reason"), "input_clean": controller_result.get("input_clean"), "real_input": controller_result.get("real_input")})
            self._upsert_edge(f"registry_controller:{task_id}", "controller_registry", node_id, "materializes")
            self._upsert_edge(f"controller_input:{task_id}", node_id, "input_ownership", "uses")
        inflight = _mapping(runtime_result.get("inflight_task"))
        active_count = _integer(inflight.get("active_task_count"))
        self._upsert_node("inflight_task_supervisor", "controller_supervisor", TOPOLOGY_STATUS_COMPLETED if active_count == 0 else TOPOLOGY_STATUS_ACTIVE, "Runner In-flight Task Supervisor", details={"active_task_count": active_count, "one_active_task_invariant": inflight.get("one_active_task_invariant"), "shutdown": inflight.get("shutdown")})
        self._upsert_edge("runner_inflight_supervisor", "unique_runner", "inflight_task_supervisor", "supervises")

    def record_terminal(
        self,
        *,
        lifecycle_state: str,
        terminal_reason: str,
        service_diagnostics: Mapping[str, Any] | None = None,
        runtime_result: Mapping[str, Any] | None = None,
    ) -> None:
        with self._lock:
            if self._terminal:
                self._rejected_source_fact_count += 1
                return
            diagnostics = _mapping(service_diagnostics)
            result = _mapping(runtime_result)
            capture_product = _mapping(diagnostics.get("capture_backend_product"))
            model = _mapping(diagnostics.get("approved_model_runtime"))
            input_product = _mapping(diagnostics.get("generic_input_product"))
            if not input_product:
                input_product = _mapping(diagnostics.get("supervised_desktop_io"))
            controller_product = _mapping(diagnostics.get("controller_product"))
            if capture_product:
                self._project_capture(capture_product)
            if model:
                self._project_model(model)
            if input_product:
                self._project_input(input_product)
            if controller_product or result.get("controller_task_results"):
                self._project_controllers(controller_product, result)
            terminal_status = TOPOLOGY_STATUS_COMPLETED if lifecycle_state == "SUCCEEDED" else (
                TOPOLOGY_STATUS_CANCELLED if lifecycle_state == "CANCELLED" else TOPOLOGY_STATUS_FAILED
            )
            for node_id, node in list(self._nodes.items()):
                if lifecycle_state == "SUCCEEDED" and node.status in {
                    TOPOLOGY_STATUS_ACTIVE, TOPOLOGY_STATUS_READY, TOPOLOGY_STATUS_MATERIALIZING
                }:
                    projected_status = (
                        TOPOLOGY_STATUS_FAILED
                        if node.kind == "frame_lease" and self._active_frame_lease_count > 0
                        else TOPOLOGY_STATUS_COMPLETED
                    )
                    self._upsert_node(
                        node_id, node.kind, projected_status, node.label,
                        identity=node.identity, parent_id=node.parent_id,
                        freshness_subject_id=node.freshness_subject_id,
                    )
                elif lifecycle_state != "SUCCEEDED" and node.status in {
                    TOPOLOGY_STATUS_ACTIVE, TOPOLOGY_STATUS_MATERIALIZING
                }:
                    self._upsert_node(
                        node_id, node.kind, terminal_status, node.label,
                        identity=node.identity, parent_id=node.parent_id,
                        freshness_subject_id=node.freshness_subject_id,
                    )
            self._upsert_node("canonical_product_service", "product_service", terminal_status, "Canonical Product Run Service", details={"terminal_reason": terminal_reason})
            self._terminal = True
            self._bump()

    def snapshot(self) -> ProductRuntimeTopology:
        with self._lock:
            freshness = tuple(self._freshness[key] for key in sorted(self._freshness))
            nodes = tuple(self._nodes[key] for key in sorted(self._nodes))
            edges = tuple(self._edges[key] for key in sorted(self._edges))
            return ProductRuntimeTopology(
                schema=PRODUCT_RUNTIME_TOPOLOGY_SCHEMA,
                contract=PRODUCT_RUNTIME_TOPOLOGY_CONTRACT,
                revision=self._revision,
                run_id=self.run_id,
                observed_at=_utc_timestamp_ms(),
                terminal=self._terminal,
                nodes=nodes,
                edges=edges,
                freshness=freshness,
                generation_consistent=bool(self._generation_consistent),
                stale_subject_count=sum(item.status == FRESHNESS_STALE for item in freshness),
                unknown_subject_count=sum(item.status == FRESHNESS_UNKNOWN for item in freshness),
                active_frame_lease_count=int(self._active_frame_lease_count),
                input_ownership_clean=self._input_ownership_clean,
                source_fact_count=int(self._source_fact_count),
                rejected_source_fact_count=int(self._rejected_source_fact_count),
            )


__all__ = [
    "PRODUCT_RUNTIME_TOPOLOGY_SCHEMA",
    "PRODUCT_RUNTIME_TOPOLOGY_CONTRACT",
    "TOPOLOGY_STATUS_PLANNED",
    "TOPOLOGY_STATUS_MATERIALIZING",
    "TOPOLOGY_STATUS_READY",
    "TOPOLOGY_STATUS_ACTIVE",
    "TOPOLOGY_STATUS_COMPLETED",
    "TOPOLOGY_STATUS_CANCELLED",
    "TOPOLOGY_STATUS_FAILED",
    "TOPOLOGY_STATUS_UNAVAILABLE",
    "TOPOLOGY_STATUS_UNKNOWN",
    "FRESHNESS_FRESH",
    "FRESHNESS_STALE",
    "FRESHNESS_UNKNOWN",
    "FRESHNESS_NOT_APPLICABLE",
    "RuntimeTopologyGeneration",
    "RuntimeFreshnessRecord",
    "RuntimeTopologyNode",
    "RuntimeTopologyEdge",
    "ProductRuntimeTopology",
    "ProductRuntimeTopologyBuilder",
    "empty_product_runtime_topology",
]
