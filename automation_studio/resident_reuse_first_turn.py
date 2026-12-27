from __future__ import annotations

"""P2S1 fresh SceneState-grounded reuse-first repeated-turn bridge.

This module does not create a game loop. It exposes one explicit-call
advance_once boundary that composes already-existing product contracts:

    caller-supplied committed SceneState
    -> existing SceneState recency comparison
    -> existing BE1 Resident-context adapter / projection
    -> existing pending BE4 ACTION_PROPOSAL
    -> sealed P2S0 learned-skill dispatch
    -> existing BE5 canonical execution
    -> sanitized RECENT_ACTION_RESULT carried to the next explicit turn

Only detached continuity facts are retained per Resident session. There is no
capture refresh, provider invocation, Blueprint authoring, scheduler, Runner,
InputService, automatic retry, or hidden action planner here.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import time
from typing import Any, Mapping

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.brain_context_projection import (
    BrainContextProjection,
    BrainContextSourceFact,
    BrainContextProjectionError,
    create_brain_context_source_fact,
    project_brain_context,
)
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.resident_learned_skill_dispatch import (
    ResidentLearnedSkillDispatchOutcome,
    dispatch_resident_learned_skill_once,
)
from automation_studio.scene_state_source import (
    SceneStateRecencyResult,
    compare_scene_state_recency,
    project_scene_state_age_validity,
)


RESIDENT_REUSE_FIRST_TURN_CONTRACT = (
    "p2s1_explicit_turn_caller_supplied_committed_scenestate_existing_recency_contract_"
    "existing_be1_resident_context_adapter_pending_be4_action_sealed_p2s0_registry_reuse_"
    "existing_be5_canonical_execution_sanitized_result_continuity_no_capture_provider_authoring_"
    "scheduler_second_registry_second_runner_hidden_planner_or_automatic_retry_v0_1"
)
RESIDENT_REUSE_FIRST_PREPARED_TURN_SCHEMA = "resident_reuse_first_prepared_turn_v0_1"
RESIDENT_REUSE_FIRST_TURN_OUTCOME_SCHEMA = "resident_reuse_first_turn_outcome_v0_1"
RESIDENT_REUSE_FIRST_TURN_DIAGNOSTICS_SCHEMA = "resident_reuse_first_turn_diagnostics_v0_1"


class ResidentReuseFirstTurnError(ValueError):
    pass


class ResidentSceneContextCapacityError(ResidentReuseFirstTurnError):
    """Raised only while preparing scene evidence, before planning or dispatch."""


def _scene_semantic_payload(scene: Mapping[str, Any]) -> dict[str, Any]:
    """Brain view only; full SceneState remains with the runtime/effect owners.

    Preserve semantic values exactly, without string/list truncation. Repeated
    OCR geometry and internal activation/fusion/capture diagnostics are not
    skill-selection evidence. The fact also hashes the complete original scene.
    """
    payload = {k: scene[k] for k in (
        "schema", "schema_version", "scene_id", "phase_id", "room_id", "ui_state",
        "coordinate_space", "coordinate_reference", "observation_id", "frame_id", "observed_at_ms", "expires_at_ms", "fresh",
        "facts", "measurements", "entities", "player", "ui", "scene_context",
        "temporal_scene", "evidence_ids", "source_kind", "semantic_action",
    ) if k in scene}
    for group in ("text", "observations"):
        payload[group] = {
            key: {k: item[k] for k in (
                "value", "text", "confidence", "negative_confidence", "matched",
                "measurement", "score", "entity_id", "entity_role", "observer_id",
                "observer_type", "output", "point", "box", "instances", "instance_count",
                "sample_count", "match_count", "aggregate_match_count", "authoritative_absence",
                "authoritative_negative", "component_extraction_complete", "reason",
                "coordinate_space", "frame_id", "evidence_ids", "source_event_ids",
                "source_observer_ids", "source_types",
            ) if k in item} if isinstance(item, Mapping) else item
            for key, item in scene.get(group, {}).items()
        }
    manifest = scene.get("perception", {}).get("frame_manifest", {})
    payload["perception"] = {"frame_manifest": {k: manifest[k] for k in (
        "frame_id", "captured_at_monotonic", "materialization_id", "backend_id",
        "source_generation", "backend_generation", "device_generation", "window_generation",
        "coordinate_space", "capture_region", "content_size",
    ) if k in manifest}}
    payload["navigation"] = {k: scene["navigation"][k] for k in (
        "target_id", "target_track_id", "target_position", "target_continuity", "distance", "target_temporarily_lost", "evidence_ids",
    ) if k in scene.get("navigation", {})}
    return payload


def _scene_recency_snapshot(scene_state: Mapping[str, Any]) -> dict[str, Any]:
    """Retain only the existing recency/identity fields, never the SceneState body."""
    perception = scene_state.get("perception")
    perception = dict(perception) if isinstance(perception, Mapping) else {}
    manifest = perception.get("frame_manifest")
    manifest = dict(manifest) if isinstance(manifest, Mapping) else {}
    keep = (
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
        "frame_id",
        "captured_at_monotonic",
    )
    compact_manifest = {key: manifest.get(key) for key in keep if key in manifest}
    return {
        "frame_id": str(scene_state.get("frame_id", manifest.get("frame_id", "")) or ""),
        "coordinate_space": str(
            scene_state.get("coordinate_space", manifest.get("coordinate_space", "")) or ""
        ),
        "observed_at_ms": _scene_observed_at_ms(scene_state),
        "perception": {"frame_manifest": compact_manifest},
    }


def _scene_observed_at_ms(scene_state: Mapping[str, Any]) -> int:
    try:
        return int(scene_state.get("observed_at_ms", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _scene_frame_ref(scene_state: Mapping[str, Any], *, fallback: str) -> str:
    frame_id = str(scene_state.get("frame_id", "") or "").strip()
    if frame_id:
        return frame_id
    perception = scene_state.get("perception")
    if isinstance(perception, Mapping):
        manifest = perception.get("frame_manifest")
        if isinstance(manifest, Mapping):
            frame_id = str(manifest.get("frame_id", "") or "").strip()
            if frame_id:
                return frame_id
    return fallback


@dataclass(frozen=True, slots=True)
class ResidentReuseFirstPreparedTurn:
    session_id: str
    work_ref: str
    expected_turn_index: int
    scene_recency: SceneStateRecencyResult
    scene_snapshot: Mapping[str, Any] = field(repr=False)
    projection: BrainContextProjection = field(repr=False)
    prior_safe_result_carried: bool = False
    prepared_at_ms: int = 0
    schema: str = RESIDENT_REUSE_FIRST_PREPARED_TURN_SCHEMA
    contract: str = RESIDENT_REUSE_FIRST_TURN_CONTRACT

    def safe_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "expected_turn_index": int(self.expected_turn_index),
            "scene_recency": {
                "is_newer": bool(self.scene_recency.is_newer),
                "reason": self.scene_recency.reason,
            },
            "prior_safe_result_carried": bool(self.prior_safe_result_carried),
            "prepared_at_ms": int(self.prepared_at_ms),
            "execution_started_at_prepare": False,
            "scene_continuity_committed_at_prepare": False,
            "work_consumed_at_prepare": False,
        }


@dataclass(frozen=True, slots=True)
class ResidentReuseFirstTurnOutcome:
    session_id: str
    work_ref: str
    turn_index: int
    scene_recency: SceneStateRecencyResult
    projection: BrainContextProjection = field(repr=False)
    dispatch: ResidentLearnedSkillDispatchOutcome = field(repr=False)
    prior_safe_result_carried: bool = False
    schema: str = RESIDENT_REUSE_FIRST_TURN_OUTCOME_SCHEMA
    contract: str = RESIDENT_REUSE_FIRST_TURN_CONTRACT

    def safe_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "turn_index": int(self.turn_index),
            "scene_recency": {
                "is_newer": bool(self.scene_recency.is_newer),
                "reason": self.scene_recency.reason,
            },
            "prior_safe_result_carried": bool(self.prior_safe_result_carried),
            "selected_skill_ref": self.dispatch.plan.selected_safe_ref,
            "selected_display_name": self.dispatch.plan.selected_display_name,
            "result_status": self.dispatch.be5_result.status,
            "effect_known": bool(self.dispatch.be5_result.effect_known),
            "retry_safe": bool(self.dispatch.be5_result.retry_safe),
            "same_resident_session": self.dispatch.be5_result.session_id == self.session_id,
            "fresh_scene_required": True,
            "scene_state_adapter_reused": True,
            "p2s0_dispatch_reused": True,
            "canonical_product_service_reused": True,
            "standard_compiler_required": True,
            "unique_runner_required": True,
            "second_runner": False,
            "capture_refresh": False,
            "provider_invocation": False,
            "brain_reauthoring": False,
            "background_scheduler": False,
            "automatic_retry": False,
        }


class ResidentReuseFirstTurnCoordinator:
    """Bounded explicit-call continuity over the sealed P2S0 dispatch path."""

    def __init__(
        self,
        kernel: BrainTaskKernel,
        capability_registry: LearnedCapabilityRegistryRepository,
        *,
        application_run_owner: ApplicationRunOwner,
        max_turns_per_session: int = 64,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        self._application_run_owner = application_run_owner
        if not isinstance(kernel, BrainTaskKernel):
            raise TypeError("P2S1_BRAIN_TASK_KERNEL_REQUIRED")
        if not isinstance(capability_registry, LearnedCapabilityRegistryRepository):
            raise TypeError("P2S1_LEARNED_CAPABILITY_REGISTRY_REQUIRED")
        if isinstance(max_turns_per_session, bool) or not 1 <= int(max_turns_per_session) <= 4096:
            raise ResidentReuseFirstTurnError("P2S1_TURN_BUDGET_INVALID")
        self._kernel = kernel
        self._registry = capability_registry
        self._max_turns = int(max_turns_per_session)
        self._last_scene: dict[str, dict[str, Any]] = {}
        self._last_safe_result: dict[str, BrainContextSourceFact] = {}
        self._turn_count: dict[str, int] = {}

    def _projection_for_turn(
        self,
        *,
        session_id: str,
        work_ref: str,
        scene_state: Mapping[str, Any],
        now_ms: int,
    ) -> tuple[BrainContextProjection, SceneStateRecencyResult, bool]:
        session = self._kernel.session(session_id)
        if session.status != "RUNNING":
            raise ResidentReuseFirstTurnError("P2S1_SESSION_NOT_RUNNING")
        try:
            work = session.outstanding_work[work_ref]
        except KeyError as exc:
            raise ResidentReuseFirstTurnError("P2S1_WORK_NOT_FOUND") from exc
        if work.status != "PENDING":
            raise ResidentReuseFirstTurnError("P2S1_WORK_NOT_PENDING")
        if work.work_kind != "ACTION_PROPOSAL":
            raise ResidentReuseFirstTurnError("P2S1_WORK_NOT_ACTION_PROPOSAL")

        scene = dict(scene_state)
        observed_at_ms = _scene_observed_at_ms(scene)
        if observed_at_ms <= 0:
            raise ResidentReuseFirstTurnError("P2S1_SCENE_OBSERVED_AT_REQUIRED")

        reference = self._last_scene.get(session_id)
        recency = compare_scene_state_recency(reference, scene)
        if not recency.is_newer:
            raise ResidentReuseFirstTurnError(f"P2S1_SCENE_NOT_STRICTLY_NEWER:{recency.reason}")

        frame_ref = _scene_frame_ref(
            scene,
            fallback=f"p2s1.scene.{session_id}.{self._turn_count.get(session_id, 0) + 1}",
        )
        manifest = scene.get("perception", {}).get("frame_manifest", {})
        captured = manifest.get("captured_at_monotonic")
        expires = observed_at_ms + 15_000
        freshness = "FRESH"
        if captured is not None and (scene.get("schema", scene.get("schema_version")) == "scene_state_v0_1" or "expires_at_ms" in scene):
            # A real SceneState's capture clock is monotonic. The generic
            # Resident metadata sample's 15s TTL is not its evidence lifetime.
            moment = time.monotonic()
            validity = project_scene_state_age_validity(scene, now_ms=moment * 1000)
            epoch_capture = int(time.time() * 1000) - int((moment - float(captured)) * 1000)
            observed_at_ms = epoch_capture
            expires = epoch_capture + validity.max_age_ms
            freshness = "FRESH" if validity.is_current else "STALE"
        try:
            scene_fact = create_brain_context_source_fact(kind="FRESH_EVIDENCE", ref=frame_ref,
                source_schema=scene.get("schema", scene.get("schema_version", "scene_state_v0_1")),
                payload=_scene_semantic_payload(scene),
                summary="Scene semantics; original frame provenance and capture age retained, runtime diagnostics excluded.",
                observed_at_ms=observed_at_ms, expires_at_ms=expires, freshness=freshness,
                priority=95, provenance_refs=(frame_ref,),
                source_content_hash="sha256:" + sha256(json.dumps(scene, ensure_ascii=False,
                    sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest())
        except BrainContextProjectionError as exc:
            if str(exc) != "BE1_CONTEXT_PAYLOAD_TOO_LARGE":
                raise
            raise ResidentSceneContextCapacityError("P2S1_SCENE_SEMANTIC_PAYLOAD_TOO_LARGE") from exc
        facts = [scene_fact]
        facts.extend(self._kernel.outstanding_work_source_facts(session_id, now_ms=now_ms))
        prior = self._last_safe_result.get(session_id)
        prior_carried = prior is not None
        if prior is not None:
            facts.append(prior)

        projection = project_brain_context(
            goal_ref=session.goal_ref,
            goal_summary=session.goal_summary,
            constraints=session.constraints,
            source_facts=tuple(facts),
            now_ms=now_ms,
            projection_id=f"brain.context.projection.p2s1.{session_id}.{self._turn_count.get(session_id, 0) + 1}",
        )
        if not any(
            item.source.kind == "FRESH_EVIDENCE" and item.effective_freshness == "FRESH"
            for item in projection.selected
        ):
            raise ResidentReuseFirstTurnError("P2S1_FRESH_SCENE_NOT_ADMITTED_TO_BE1")
        return projection, recency, prior_carried

    def prepare_turn(
        self,
        *,
        session_id: str,
        work_ref: str,
        scene_state: Mapping[str, Any],
        now_ms: int | None = None,
    ) -> ResidentReuseFirstPreparedTurn:
        current_turns = int(self._turn_count.get(session_id, 0))
        if current_turns >= self._max_turns:
            raise ResidentReuseFirstTurnError("P2S1_TURN_BUDGET_EXHAUSTED")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise ResidentReuseFirstTurnError("P2S1_NOW_INVALID")
        if not isinstance(scene_state, Mapping):
            raise ResidentReuseFirstTurnError("P2S1_SCENE_STATE_MAPPING_REQUIRED")

        projection, recency, prior_carried = self._projection_for_turn(
            session_id=session_id,
            work_ref=work_ref,
            scene_state=scene_state,
            now_ms=now,
        )
        return ResidentReuseFirstPreparedTurn(
            session_id=session_id,
            work_ref=work_ref,
            expected_turn_index=current_turns + 1,
            scene_recency=recency,
            scene_snapshot=_scene_recency_snapshot(scene_state),
            projection=projection,
            prior_safe_result_carried=prior_carried,
            prepared_at_ms=now,
        )

    def commit_prepared_turn(
        self,
        prepared: ResidentReuseFirstPreparedTurn,
        dispatch: ResidentLearnedSkillDispatchOutcome,
    ) -> ResidentReuseFirstTurnOutcome:
        with self._kernel.transition_lock:
            if not isinstance(prepared, ResidentReuseFirstPreparedTurn):
                raise ResidentReuseFirstTurnError("P2S1_PREPARED_TURN_REQUIRED")
            if not isinstance(dispatch, ResidentLearnedSkillDispatchOutcome):
                raise ResidentReuseFirstTurnError("P2S1_DISPATCH_OUTCOME_REQUIRED")
            current_turns = int(self._turn_count.get(prepared.session_id, 0))
            if prepared.expected_turn_index != current_turns + 1:
                raise ResidentReuseFirstTurnError("P2S1_PREPARED_TURN_STATE_CHANGED")
            if (
                dispatch.plan.session_id != prepared.session_id
                or dispatch.plan.work_ref != prepared.work_ref
                or dispatch.plan.projection_digest != prepared.projection.projection_digest
            ):
                raise ResidentReuseFirstTurnError("P2S1_DISPATCH_OUTCOME_PREPARED_TURN_MISMATCH")
            session = self._kernel.session(prepared.session_id)
            work = session.outstanding_work.get(prepared.work_ref)
            cancelled_drain = session.cancellation_event.is_set() and work is not None and work.status == "CANCELLED"
            if work is None or (work.status != "RESOLVED" and not cancelled_drain):
                raise ResidentReuseFirstTurnError("P2S1_DISPATCH_WORK_NOT_RESOLVED")

            # An issued action must still drain its exact canonical cleanup receipt.
            # This receipt does not resolve cancelled cognitive work or seed another turn.
            if not cancelled_drain:
                self._last_scene[prepared.session_id] = dict(prepared.scene_snapshot)
                self._last_safe_result[prepared.session_id] = dispatch.recent_action_fact
                self._turn_count[prepared.session_id] = prepared.expected_turn_index
            return ResidentReuseFirstTurnOutcome(
                session_id=prepared.session_id,
                work_ref=prepared.work_ref,
                turn_index=prepared.expected_turn_index,
                scene_recency=prepared.scene_recency,
                projection=prepared.projection,
                dispatch=dispatch,
                prior_safe_result_carried=prepared.prior_safe_result_carried,
            )

    def execute_prepared_turn(
        self,
        prepared: ResidentReuseFirstPreparedTurn,
        *,
        services: Any = None,
        execution_settings: Mapping[str, Any] | None = None,
        max_candidates: int = 32,
        max_steps: int = 100,
        run_timeout_ms: int = 60_000,
        now_ms: int | None = None,
    ) -> ResidentReuseFirstTurnOutcome:
        if not isinstance(prepared, ResidentReuseFirstPreparedTurn):
            raise ResidentReuseFirstTurnError("P2S1_PREPARED_TURN_REQUIRED")
        current_turns = int(self._turn_count.get(prepared.session_id, 0))
        if prepared.expected_turn_index != current_turns + 1:
            raise ResidentReuseFirstTurnError("P2S1_PREPARED_TURN_STATE_CHANGED")
        session = self._kernel.session(prepared.session_id)
        try:
            work = session.outstanding_work[prepared.work_ref]
        except KeyError as exc:
            raise ResidentReuseFirstTurnError("P2S1_WORK_NOT_FOUND") from exc
        if work.status != "PENDING":
            raise ResidentReuseFirstTurnError("P2S1_PREPARED_WORK_NOT_PENDING")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise ResidentReuseFirstTurnError("P2S1_NOW_INVALID")

        dispatch = dispatch_resident_learned_skill_once(
            self._kernel,
            self._registry,
            session_id=prepared.session_id,
            work_ref=prepared.work_ref,
            current_projection=prepared.projection,
            application_run_owner=self._application_run_owner,
            services=services,
            execution_settings=execution_settings,
            max_candidates=max_candidates,
            max_steps=max_steps,
            run_timeout_ms=run_timeout_ms,
            now_ms=now,
        )
        return self.commit_prepared_turn(prepared, dispatch)

    def advance_once(
        self,
        *,
        session_id: str,
        work_ref: str,
        scene_state: Mapping[str, Any],
        services: Any = None,
        execution_settings: Mapping[str, Any] | None = None,
        max_candidates: int = 32,
        max_steps: int = 100,
        run_timeout_ms: int = 60_000,
        now_ms: int | None = None,
    ) -> ResidentReuseFirstTurnOutcome:
        prepared = self.prepare_turn(
            session_id=session_id,
            work_ref=work_ref,
            scene_state=scene_state,
            now_ms=now_ms,
        )
        return self.execute_prepared_turn(
            prepared,
            services=services,
            execution_settings=execution_settings,
            max_candidates=max_candidates,
            max_steps=max_steps,
            run_timeout_ms=run_timeout_ms,
            now_ms=now_ms,
        )

    def diagnostics(self, session_id: str) -> dict[str, Any]:
        last_result = self._last_safe_result.get(session_id)
        return {
            "schema": RESIDENT_REUSE_FIRST_TURN_DIAGNOSTICS_SCHEMA,
            "contract": RESIDENT_REUSE_FIRST_TURN_CONTRACT,
            "session_id": str(session_id),
            "turn_count": int(self._turn_count.get(session_id, 0)),
            "max_turns_per_session": self._max_turns,
            "has_previous_scene": session_id in self._last_scene,
            "has_previous_safe_result": last_result is not None,
            "previous_result_status": str(last_result.payload.get("status", "")) if last_result else "",
            "detached_scene_recency_continuity_only": True,
            "capture_refresh_present": False,
            "provider_invocation_present": False,
            "brain_reauthoring_present": False,
            "background_loop_present": False,
            "second_scheduler_present": False,
            "second_registry_present": False,
            "second_runtime_present": False,
            "automatic_retry": False,
            "direct_input_authority": False,
        }


def resident_reuse_first_turn_authority_facts() -> dict[str, Any]:
    return {
        "schema": RESIDENT_REUSE_FIRST_TURN_DIAGNOSTICS_SCHEMA,
        "contract": RESIDENT_REUSE_FIRST_TURN_CONTRACT,
        "scene_state_recency_contract_reused": True,
        "be1_resident_context_adapter_reused": True,
        "brain_task_session_reused": True,
        "p2s0_dispatch_reused": True,
        "learned_capability_registry_reused": True,
        "brain_action_closed_loop_reused": True,
        "canonical_product_service_reused": True,
        "strictly_newer_scene_required": True,
        "prior_sanitized_result_continuity": True,
        "prepare_execute_split_available": True,
        "external_dispatch_commit_available": True,
        "advance_once_compatibility_preserved": True,
        "prepare_has_execution_authority": False,
        "explicit_call_only": True,
        "capture_refresh_present": False,
        "provider_invocation_present": False,
        "brain_reauthoring_present": False,
        "background_loop_present": False,
        "second_scheduler_present": False,
        "second_registry_present": False,
        "second_runtime_present": False,
        "direct_runner_authority": False,
        "direct_input_authority": False,
        "automatic_retry": False,
    }


__all__ = [
    "RESIDENT_REUSE_FIRST_TURN_CONTRACT",
    "RESIDENT_REUSE_FIRST_PREPARED_TURN_SCHEMA",
    "RESIDENT_REUSE_FIRST_TURN_OUTCOME_SCHEMA",
    "RESIDENT_REUSE_FIRST_TURN_DIAGNOSTICS_SCHEMA",
    "ResidentReuseFirstTurnError",
    "ResidentSceneContextCapacityError",
    "ResidentReuseFirstPreparedTurn",
    "ResidentReuseFirstTurnOutcome",
    "ResidentReuseFirstTurnCoordinator",
    "resident_reuse_first_turn_authority_facts",
]
