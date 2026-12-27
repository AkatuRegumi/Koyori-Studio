from __future__ import annotations

"""P2S5 explicit Resident Brain ACTION_PROPOSAL -> sealed Player-2 handoff.

This module closes one lifecycle composition gap only.  BE3/BE4 already create a
pending ACTION_PROPOSAL.  P2S5 obtains exactly one fresh SceneState from an
existing product-owned Resident observation supplier and delegates the work to
the sealed P2S4/P2S3 Player-2 chain.

It is not a scheduler, action queue, provider loop, capture loop, Runner, input
backend, learning pipeline or registry.  Missing skill, Player-1 ownership
denial and unavailable fresh observation return control to the caller without
retrying or consuming the pending work.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import time
from typing import Any, Callable, Mapping

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.brain_context_projection import BrainContextSourceFact
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.player2_input_coexistence import Player2InputCoexistenceCoordinator
from automation_studio.resident_reuse_first_turn import ResidentSceneContextCapacityError
from automation_studio.player2_missing_skill_escalation import (
    STATUS_TEACH_OR_AUTHOR_REQUIRED,
    Player2MissingSkillEscalationCoordinator,
    Player2MissingSkillEscalationOutcome,
)


PLAYER2_RESIDENT_ACTION_HANDOFF_SCHEMA = "player2_resident_action_handoff_v0_1"
PLAYER2_RESIDENT_ACTION_HANDOFF_OUTCOME_SCHEMA = "player2_resident_action_handoff_outcome_v0_1"
PLAYER2_RESIDENT_ACTION_HANDOFF_CONTRACT = (
    "p2s5_be4_pending_action_proposal_one_explicit_existing_resident_fresh_scene_observation_"
    "sealed_p2s4_p2s3_p2s0_p2s2_canonical_body_same_session_result_no_hidden_retry_scheduler_"
    "second_registry_runtime_provider_or_direct_brain_input_authority_v0_1"
)

STATUS_EXECUTED_CLEAN = "EXECUTED_CLEAN"
STATUS_OWNERSHIP_DENIED = "OWNERSHIP_DENIED"
STATUS_SCENE_STATE_UNAVAILABLE = "SCENE_STATE_UNAVAILABLE"
STATUS_PLAYER2_ACTION_INCOMPLETE = "PLAYER2_ACTION_INCOMPLETE"

FreshSceneSupplier = Callable[[], Any]
SOURCE_FIELDS = ("materialization_id", "source_generation", "backend_generation", "device_generation", "window_generation")


def scene_source_ref(fields):
    return sha256(json.dumps(dict(fields), sort_keys=True).encode()).hexdigest()


class Player2ResidentActionHandoffError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Player2ResidentActionHandoffOutcome:
    session_id: str
    work_ref: str
    status: str
    scene_observed: bool
    scene_ref: str = ""
    p2s4_outcome: Player2MissingSkillEscalationOutcome | None = field(default=None, repr=False)
    recent_action_fact: BrainContextSourceFact | None = field(default=None, repr=False, compare=False)
    reason: str = ""
    schema: str = PLAYER2_RESIDENT_ACTION_HANDOFF_OUTCOME_SCHEMA
    contract: str = PLAYER2_RESIDENT_ACTION_HANDOFF_CONTRACT
    scene_diagnostics: Mapping[str, Any] = field(default_factory=dict)

    @property
    def executed(self) -> bool:
        return bool(
            self.status == STATUS_EXECUTED_CLEAN
            and self.p2s4_outcome is not None
            and self.p2s4_outcome.executed
        )

    @property
    def pause_required(self) -> bool:
        return self.status in {
            STATUS_TEACH_OR_AUTHOR_REQUIRED,
            STATUS_OWNERSHIP_DENIED,
            STATUS_SCENE_STATE_UNAVAILABLE,
        }

    @property
    def ok(self) -> bool:
        return self.executed or self.pause_required

    def safe_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "status": self.status,
            "reason": self.reason,
            "scene_diagnostics": dict(self.scene_diagnostics),
            "scene_observed": bool(self.scene_observed),
            "scene_ref": self.scene_ref,
            "executed": bool(self.executed),
            "pause_required": bool(self.pause_required),
            "p2s4_outcome": (
                self.p2s4_outcome.to_dict()
                if self.p2s4_outcome is not None
                else None
            ),
            "recent_action_result_ref": (
                self.recent_action_fact.ref if self.recent_action_fact is not None else ""
            ),
            "fresh_scene_supplier_calls_for_this_handoff": 1,
            "automatic_retry": False,
            "automatic_followup": False,
            "background_scheduler": False,
            "provider_invocation_owned_here": False,
            "second_registry": False,
            "second_runtime": False,
            "direct_brain_input_authority": False,
        }


class Player2ResidentActionHandoffService:
    """Bind one BE4 kernel lazily and reuse one sealed P2S4 coordinator."""

    def __init__(
        self,
        capability_registry: LearnedCapabilityRegistryRepository,
        input_coexistence: Player2InputCoexistenceCoordinator,
        fresh_scene_supplier: FreshSceneSupplier,
        *,
        max_turns_per_session: int = 64,
        application_run_owner: ApplicationRunOwner,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        if not isinstance(capability_registry, LearnedCapabilityRegistryRepository):
            raise TypeError("P2S5_LEARNED_CAPABILITY_REGISTRY_REQUIRED")
        if not isinstance(input_coexistence, Player2InputCoexistenceCoordinator):
            raise TypeError("P2S5_INPUT_COEXISTENCE_REQUIRED")
        if not callable(fresh_scene_supplier):
            raise TypeError("P2S5_FRESH_SCENE_SUPPLIER_REQUIRED")
        if not 1 <= int(max_turns_per_session) <= 1024:
            raise Player2ResidentActionHandoffError("P2S5_MAX_TURNS_INVALID")
        self._registry = capability_registry
        self._input = input_coexistence
        self._fresh_scene_supplier = fresh_scene_supplier
        self._max_turns = int(max_turns_per_session)
        self._application_run_owner = application_run_owner
        self._kernel: BrainTaskKernel | None = None
        self._player2: Player2MissingSkillEscalationCoordinator | None = None
        self._handoff_count = 0
        self._scene_supplier_call_count = 0
        self._executed_count = 0
        self._paused_count = 0

    @property
    def capability_registry(self) -> LearnedCapabilityRegistryRepository:
        """The existing reviewed Library-derived registry, also used for preview."""
        return self._registry

    @property
    def input_coexistence(self) -> Player2InputCoexistenceCoordinator:
        return self._input

    def _coordinator(self, kernel: BrainTaskKernel) -> Player2MissingSkillEscalationCoordinator:
        if not isinstance(kernel, BrainTaskKernel):
            raise TypeError("P2S5_BRAIN_TASK_KERNEL_REQUIRED")
        if self._kernel is None:
            self._kernel = kernel
            self._player2 = Player2MissingSkillEscalationCoordinator(
                kernel,
                self._registry,
                self._input,
                max_turns_per_session=self._max_turns,
                application_run_owner=self._application_run_owner,
            )
        elif self._kernel is not kernel:
            raise Player2ResidentActionHandoffError("P2S5_KERNEL_IDENTITY_CHANGED")
        assert self._player2 is not None
        return self._player2

    @staticmethod
    def _normalize_scene(value: Any) -> tuple[bool, dict[str, Any], str]:
        if hasattr(value, "ok") and hasattr(value, "scene_state"):
            ok = bool(getattr(value, "ok"))
            scene = getattr(value, "scene_state")
            reason = str(getattr(value, "reason", "") or "")
        elif isinstance(value, Mapping) and ("scene_state" in value or "ok" in value):
            ok = bool(value.get("ok", bool(value.get("scene_state"))))
            scene = value.get("scene_state", {})
            reason = str(value.get("reason", "") or value.get("detail", "") or "")
        elif isinstance(value, Mapping):
            ok = True
            scene = value
            reason = ""
        else:
            return False, {}, "P2S5_FRESH_SCENE_RESULT_INVALID"
        if not isinstance(scene, Mapping) or not scene:
            return False, {}, reason or "P2S5_FRESH_SCENE_EMPTY"
        return ok, dict(scene), reason

    @staticmethod
    def _scene_ref(scene_state: Mapping[str, Any]) -> str:
        frame_id = str(scene_state.get("frame_id", "") or "").strip()
        if frame_id:
            return frame_id[:256]
        perception = scene_state.get("perception")
        if isinstance(perception, Mapping):
            manifest = perception.get("frame_manifest")
            if isinstance(manifest, Mapping):
                frame_id = str(manifest.get("frame_id", "") or "").strip()
                if frame_id:
                    return frame_id[:256]
        return ""

    def consume(
        self,
        kernel: BrainTaskKernel,
        *,
        session_id: str,
        work_ref: str,
        services: Any = None,
        execution_settings: Mapping[str, Any] | None = None,
        max_candidates: int = 32,
        max_steps: int = 100,
        run_timeout_ms: int = 60_000,
        now_ms: int | None = None,
    ) -> Player2ResidentActionHandoffOutcome:
        player2 = self._coordinator(kernel)
        self._handoff_count += 1
        self._scene_supplier_call_count += 1
        work = kernel.session(session_id).outstanding_work[work_ref]
        expected_source = work.arguments.get("expected_scene_source_ref", "")
        diag = {"failure_stage": "SUPPLIER", "expected_source_ref": expected_source,
            "actual_source_ref": "", "fresh_frame_id": "", "capture_idle": None,
            "freshness": "UNKNOWN", **{key: None for key in SOURCE_FIELDS},
            "resident_source_continuity_verified": False, "materialization_changed": None}
        try:
            observed = self._fresh_scene_supplier()
        except Exception as exc:
            self._paused_count += 1
            return Player2ResidentActionHandoffOutcome(
                session_id=session_id,
                work_ref=work_ref,
                status=STATUS_SCENE_STATE_UNAVAILABLE,
                scene_observed=False,
                reason=f"P2S5_FRESH_SCENE_SUPPLIER_FAILED:{type(exc).__name__}",
                scene_diagnostics={**diag, "supplier_error": str(exc)[:512]},
            )
        scene_ok, scene_state, scene_reason = self._normalize_scene(observed)
        summary = getattr(observed, "session_summary", {}) if not isinstance(observed, Mapping) else observed.get("session_summary", {})
        perception = scene_state.get("perception", {})
        manifest = perception.get("frame_manifest", {})
        actual = {key: manifest.get(key) for key in SOURCE_FIELDS}
        expected = work.arguments.get("expected_scene_source", {})
        actual_ref = scene_source_ref(actual)
        diag.update(failure_stage="NORMALIZE", actual_source_ref=actual_ref,
            capture_health=dict(perception.get("capture_health", {})),
            fresh_frame_id=self._scene_ref(scene_state), capture_idle=perception.get("capture_idle"),
            freshness=scene_state.get("fresh", "UNKNOWN"), supplier_reason=scene_reason[:512],
            supplier_error=str(summary.get("error", ""))[:1024], **actual)
        if not scene_ok and diag["supplier_error"]:
            diag["capture_health"] = {"status": "UNAVAILABLE", "fresh_capture": False,
                "reason": diag["supplier_error"][:512]}
        if expected:
            diag["expected_frame_source"] = dict(expected)
            diag["materialization_changed"] = actual["materialization_id"] != expected.get("materialization_id")
        if not scene_ok and any(code in (diag["supplier_error"] + scene_reason) for code in
                ("CAPTURE_SOURCE_TARGET_DESTROYED", "WINDOW_TARGET", "WINDOW_LEASE")):
            scene_reason = "P2S5_WINDOW_TARGET_UNAVAILABLE"
        if scene_ok and diag["capture_idle"]:
            scene_ok, scene_reason = False, "P2S5_CAPTURE_IDLE_NO_NEW_FRAME"
            diag["failure_stage"] = "CAPTURE"
        if scene_ok and expected_source:
            diag["failure_stage"] = "SOURCE"
            resident_expected = work.arguments.get("expected_resident_observation_binding", {})
            resident_actual = summary.get("observation_binding", {})
            schema = getattr(observed, "schema", "") if not isinstance(observed, Mapping) else observed.get("schema", "")
            if resident_expected:
                if schema != "resident_observation_result_v0_1" or not resident_actual:
                    scene_ok, scene_reason = False, "P2S5_RESIDENT_SOURCE_ATTESTATION_REQUIRED"
                elif resident_actual.get("window_identity_ref") != resident_expected.get("window_identity_ref"):
                    scene_ok, scene_reason = False, "P2S5_WINDOW_TARGET_IDENTITY_CHANGED"
                elif resident_actual.get("source_identity_ref") != resident_expected.get("source_identity_ref"):
                    scene_ok, scene_reason = False, "P2S5_RESIDENT_SOURCE_IDENTITY_CHANGED"
                elif resident_actual.get("configuration_revision") != resident_expected.get("configuration_revision"):
                    scene_ok, scene_reason = False, "P2S5_OBSERVATION_CONFIGURATION_CHANGED"
                else:
                    diag["resident_source_continuity_verified"] = True
            if scene_ok and not manifest:
                scene_ok, scene_reason = False, "P2S5_FRESH_FRAME_UNAVAILABLE"
            elif scene_ok and expected and any(actual[key] != expected.get(key) for key in SOURCE_FIELDS[1:]):
                scene_ok, scene_reason = False, "P2S5_SOURCE_GENERATION_MISMATCH"
            elif scene_ok and actual_ref != expected_source and not (expected and diag["materialization_changed"] is True and diag["resident_source_continuity_verified"]):
                scene_ok, scene_reason = False, ("P2S5_SOURCE_MATERIALIZATION_CHANGED" if expected and diag["materialization_changed"]
                    else "P2S5_SCENE_SOURCE_MISMATCH")
            if scene_ok and manifest.get("captured_at_monotonic") is not None:
                from automation_studio.scene_state_source import project_scene_state_age_validity
                validity = project_scene_state_age_validity(scene_state, now_ms=time.monotonic() * 1000)
                diag["freshness"] = validity.to_dict()
                if not validity.is_current:
                    scene_ok, scene_reason = False, ("P2S5_FRESH_SCENE_EXPIRED" if scene_state.get("fresh") is True and validity.status == "STALE"
                        else "P2S5_FRESH_SCENE_NOT_CURRENT")
                    diag["failure_stage"] = "FRESHNESS"
            if scene_ok and not (scene_state.get("facts") or scene_state.get("text")):
                scene_ok, scene_reason = False, "P2S5_SCENE_FACTS_UNAVAILABLE"
                diag["failure_stage"] = "FACTS"
        if not scene_ok:
            self._paused_count += 1
            return Player2ResidentActionHandoffOutcome(
                session_id=session_id,
                work_ref=work_ref,
                status=STATUS_SCENE_STATE_UNAVAILABLE,
                scene_observed=False,
                reason=scene_reason or "P2S5_FRESH_SCENE_UNAVAILABLE",
                scene_diagnostics=diag,
            )

        diag["failure_stage"] = "ADMITTED"
        try:
            outcome = player2.advance_once(
                session_id=session_id,
                work_ref=work_ref,
                scene_state=scene_state,
                services=services,
                execution_settings=execution_settings,
                max_candidates=max_candidates,
                max_steps=max_steps,
                run_timeout_ms=run_timeout_ms,
                now_ms=now_ms,
            )
        except ResidentSceneContextCapacityError as exc:
            # This typed error is issued only by P2S1 evidence construction,
            # before P2S0 planning, InputOwnership admission or Canonical dispatch.
            self._paused_count += 1
            return Player2ResidentActionHandoffOutcome(session_id=session_id, work_ref=work_ref,
                status=STATUS_SCENE_STATE_UNAVAILABLE, scene_observed=True,
                scene_ref=self._scene_ref(scene_state), reason=str(exc),
                scene_diagnostics={**diag, "failure_stage": "BE1_PROJECTION"})
        scene_ref = self._scene_ref(scene_state)

        if outcome.escalation_required:
            self._paused_count += 1
            return Player2ResidentActionHandoffOutcome(
                session_id=session_id,
                work_ref=work_ref,
                status=STATUS_TEACH_OR_AUTHOR_REQUIRED,
                scene_observed=True,
                scene_ref=scene_ref,
                scene_diagnostics=diag,
                p2s4_outcome=outcome,
                reason="P2S4_MISSING_SKILL_ESCALATION",
            )

        if outcome.player2_outcome is not None and outcome.player2_outcome.status == STATUS_OWNERSHIP_DENIED:
            self._paused_count += 1
            return Player2ResidentActionHandoffOutcome(
                session_id=session_id,
                work_ref=work_ref,
                status=STATUS_OWNERSHIP_DENIED,
                scene_observed=True,
                scene_ref=scene_ref,
                scene_diagnostics=diag,
                p2s4_outcome=outcome,
                reason=outcome.player2_outcome.ownership_admission.reason,
            )

        if outcome.executed and outcome.ok:
            self._executed_count += 1
            recent_fact = None
            if outcome.player2_outcome is not None and outcome.player2_outcome.turn is not None:
                recent_fact = outcome.player2_outcome.turn.dispatch.recent_action_fact
            if recent_fact is None:
                return Player2ResidentActionHandoffOutcome(
                    session_id=session_id,
                    work_ref=work_ref,
                    status=STATUS_PLAYER2_ACTION_INCOMPLETE,
                    scene_observed=True,
                    scene_ref=scene_ref,
                    scene_diagnostics=diag,
                    p2s4_outcome=outcome,
                    reason="P2S5_SANITIZED_ACTION_RESULT_MISSING",
                )
            return Player2ResidentActionHandoffOutcome(
                session_id=session_id,
                work_ref=work_ref,
                status=STATUS_EXECUTED_CLEAN,
                scene_observed=True,
                scene_ref=scene_ref,
                scene_diagnostics=diag,
                p2s4_outcome=outcome,
                recent_action_fact=recent_fact,
                reason="PLAYER2_ACTION_EXECUTED_CLEAN",
            )

        return Player2ResidentActionHandoffOutcome(
            session_id=session_id,
            work_ref=work_ref,
            status=STATUS_PLAYER2_ACTION_INCOMPLETE,
            scene_observed=True,
            scene_ref=scene_ref,
            scene_diagnostics=diag,
            p2s4_outcome=outcome,
            reason="P2S5_UNEXPECTED_PLAYER2_TERMINAL",
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": PLAYER2_RESIDENT_ACTION_HANDOFF_SCHEMA,
            "contract": PLAYER2_RESIDENT_ACTION_HANDOFF_CONTRACT,
            "kernel_bound": self._kernel is not None,
            "handoff_count": int(self._handoff_count),
            "scene_supplier_call_count": int(self._scene_supplier_call_count),
            "executed_count": int(self._executed_count),
            "paused_count": int(self._paused_count),
            "one_fresh_scene_per_handoff": self._handoff_count == self._scene_supplier_call_count,
            "sealed_p2s4_reused": True,
            "sealed_p2s3_reused": True,
            "automatic_retry": False,
            "automatic_followup": False,
            "background_scheduler_present": False,
            "provider_invocation_present": False,
            "second_registry_present": False,
            "second_runtime_present": False,
            "direct_brain_input_authority": False,
        }


def player2_resident_action_handoff_authority_facts() -> dict[str, Any]:
    return {
        "schema": PLAYER2_RESIDENT_ACTION_HANDOFF_SCHEMA,
        "contract": PLAYER2_RESIDENT_ACTION_HANDOFF_CONTRACT,
        "be4_pending_action_reused": True,
        "existing_resident_fresh_scene_supplier_required": True,
        "exactly_one_scene_request_per_handoff": True,
        "sealed_p2s4_reused": True,
        "sealed_p2s3_reused": True,
        "sealed_p2s2_reused": True,
        "sealed_p2s0_reused": True,
        "same_be4_kernel_required": True,
        "sealed_p2s0_sanitized_recent_action_result_returned": True,
        "next_be1_same_session_result_handoff_supported": True,
        "missing_skill_preserves_pending_work": True,
        "ownership_denial_preserves_pending_work": True,
        "scene_unavailable_preserves_pending_work": True,
        "automatic_retry": False,
        "automatic_followup": False,
        "background_scheduler_present": False,
        "provider_invocation_present": False,
        "second_registry_present": False,
        "second_runtime_present": False,
        "direct_brain_input_authority": False,
    }


__all__ = [
    "PLAYER2_RESIDENT_ACTION_HANDOFF_SCHEMA",
    "PLAYER2_RESIDENT_ACTION_HANDOFF_OUTCOME_SCHEMA",
    "PLAYER2_RESIDENT_ACTION_HANDOFF_CONTRACT",
    "STATUS_EXECUTED_CLEAN",
    "STATUS_OWNERSHIP_DENIED",
    "STATUS_SCENE_STATE_UNAVAILABLE",
    "STATUS_PLAYER2_ACTION_INCOMPLETE",
    "Player2ResidentActionHandoffError",
    "Player2ResidentActionHandoffOutcome",
    "Player2ResidentActionHandoffService",
    "player2_resident_action_handoff_authority_facts",
]
