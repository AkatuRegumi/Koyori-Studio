from __future__ import annotations

"""P2S3 explicit multi-step Player-2 session integration.

This is a composition boundary, not a scheduler or planner.  One caller action
advances at most one already-proposed Resident ACTION_PROPOSAL:

    current SceneState
    -> sealed P2S1 prepare (freshness + BE1 projection only)
    -> sealed P2S0 Registry reuse-first skill plan
    -> sealed P2S2 non-acquiring Player-1 priority fence
    -> inject the same physical-HID InputOwnership into canonical body services
    -> exact P2S0 planned-skill BE5 / application owner / CanonicalProductRun
    -> P2S1 continuity commit
    -> canonical runtime terminal cleanup
    -> consume the exact run's canonical physical-release cleanup receipt

If ownership admission is denied, the pending ACTION_PROPOSAL and SceneState
continuity remain untouched.  A later caller may explicitly retry after
Player-1 idle + quiet-period handback.

No provider, capture refresh, hidden replan, automatic retry, background loop,
second registry/runtime, or direct Brain input authority is introduced here.
"""

from dataclasses import dataclass, field, replace
import time
from typing import Any, Mapping

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.player2_input_coexistence import (
    Player2InputCoexistenceCoordinator,
    Player2InputCoexistenceResult,
)
from automation_studio.resident_learned_skill_dispatch import (
    ResidentLearnedSkillDispatchPlan,
    execute_resident_learned_skill_dispatch_plan,
    plan_resident_learned_skill_dispatch,
)
from automation_studio.resident_reuse_first_turn import (
    ResidentReuseFirstPreparedTurn,
    ResidentReuseFirstTurnCoordinator,
    ResidentReuseFirstTurnOutcome,
)


PLAYER2_MULTISTEP_SESSION_CONTRACT = (
    "p2s3_explicit_one_turn_prepare_fresh_scene_then_p2s0_exact_skill_plan_then_nonacquiring_player1_priority_fence_"
    "then_exact_planned_be5_canonical_act_verify_p2s1_commit_then_canonical_body_clean_verify_"
    "denied_admission_preserves_work_scene_continuity_no_hidden_replan_retry_scheduler_"
    "second_registry_runtime_or_brain_input_authority_v0_1"
)
PLAYER2_MULTISTEP_SESSION_OUTCOME_SCHEMA = "player2_multistep_session_outcome_v0_1"
PLAYER2_MULTISTEP_SESSION_DIAGNOSTICS_SCHEMA = "player2_multistep_session_diagnostics_v0_1"


class Player2MultistepSessionError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Player2MultistepSessionOutcome:
    session_id: str
    work_ref: str
    status: str
    prepared: ResidentReuseFirstPreparedTurn = field(repr=False)
    skill_plan: ResidentLearnedSkillDispatchPlan = field(repr=False)
    ownership_admission: Player2InputCoexistenceResult = field(repr=False)
    turn: ResidentReuseFirstTurnOutcome | None = field(default=None, repr=False)
    terminal_body_check: Player2InputCoexistenceResult | None = field(default=None, repr=False)
    schema: str = PLAYER2_MULTISTEP_SESSION_OUTCOME_SCHEMA
    contract: str = PLAYER2_MULTISTEP_SESSION_CONTRACT

    @property
    def executed(self) -> bool:
        return self.turn is not None

    @property
    def ok(self) -> bool:
        return bool(
            self.status == "EXECUTED_CLEAN"
            and self.turn is not None
            and self.terminal_body_check is not None
            and self.terminal_body_check.ok
            and self.terminal_body_check.input_clean
        )

    def safe_dict(self) -> dict[str, Any]:
        turn = self.turn
        release = self.terminal_body_check
        return {
            "schema": self.schema,
            "contract": self.contract,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "status": self.status,
            "ok": self.ok,
            "executed": self.executed,
            "prepared": self.prepared.safe_dict(),
            "skill_plan": {
                "selected_skill_ref": self.skill_plan.selected_safe_ref,
                "selected_display_name": self.skill_plan.selected_display_name,
                "candidate_count": len(self.skill_plan.candidates),
                "execution_started": self.turn is not None,
            },
            "ownership": {
                "admitted": bool(self.ownership_admission.ok),
                "status": self.ownership_admission.status,
                "reason": self.ownership_admission.reason,
                "player1_active": bool(self.ownership_admission.player1_active),
            },
            "turn": None
            if turn is None
            else {
                "turn_index": int(turn.turn_index),
                "selected_skill_ref": turn.dispatch.plan.selected_safe_ref,
                "selected_display_name": turn.dispatch.plan.selected_display_name,
                "result_status": turn.dispatch.be5_result.status,
                "effect_known": bool(turn.dispatch.be5_result.effect_known),
                "retry_safe": bool(turn.dispatch.be5_result.retry_safe),
                "prior_safe_result_carried": bool(turn.prior_safe_result_carried),
            },
            "terminal_body_check": None
            if release is None
            else {
                "ok": bool(release.ok),
                "status": release.status,
                "reason": release.reason,
                "input_clean": bool(release.input_clean),
            },
            "same_pending_work_may_be_explicitly_reprepared_after_ownership_denial": (
                self.status == "OWNERSHIP_DENIED"
            ),
            "following_completed_turn_requires_new_action_proposal": self.executed,
            "following_completed_turn_requires_strictly_newer_scene": self.executed,
            "denied_turn_commits_scene_continuity": False,
            "hidden_replan": False,
            "automatic_retry": False,
            "background_scheduler": False,
            "provider_invocation": False,
            "capture_refresh": False,
            "second_registry": False,
            "second_runner": False,
            "direct_brain_input_authority": False,
        }


class Player2MultistepSessionCoordinator:
    """One explicit Player-2 product turn at a time."""

    def __init__(
        self,
        kernel: BrainTaskKernel,
        capability_registry: LearnedCapabilityRegistryRepository,
        input_coexistence: Player2InputCoexistenceCoordinator,
        *,
        max_turns_per_session: int = 64,
        application_run_owner: ApplicationRunOwner,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        if not isinstance(kernel, BrainTaskKernel):
            raise TypeError("P2S3_BRAIN_TASK_KERNEL_REQUIRED")
        if not isinstance(capability_registry, LearnedCapabilityRegistryRepository):
            raise TypeError("P2S3_LEARNED_CAPABILITY_REGISTRY_REQUIRED")
        if not isinstance(input_coexistence, Player2InputCoexistenceCoordinator):
            raise TypeError("P2S3_INPUT_COEXISTENCE_REQUIRED")
        self._kernel = kernel
        self._registry = capability_registry
        self._input = input_coexistence
        self._application_run_owner = application_run_owner
        if self._input.ownership is not self._application_run_owner.physical_hid_input_ownership:
            raise Player2MultistepSessionError("P2S3_APPLICATION_INPUT_OWNERSHIP_CONFLICT")
        self._reuse = ResidentReuseFirstTurnCoordinator(
            kernel,
            capability_registry,
            application_run_owner=self._application_run_owner,
            max_turns_per_session=max_turns_per_session,
        )
        self._attempt_count: dict[str, int] = {}

    @property
    def reuse_coordinator(self) -> ResidentReuseFirstTurnCoordinator:
        return self._reuse

    @property
    def input_coexistence(self) -> Player2InputCoexistenceCoordinator:
        return self._input

    def _body_services(self, services: Any) -> RuntimeServiceBundle:
        if services is None:
            base = RuntimeServiceBundle()
        elif isinstance(services, RuntimeServiceBundle):
            base = services
        else:
            raise Player2MultistepSessionError("P2S3_RUNTIME_SERVICE_BUNDLE_REQUIRED")

        existing = base.physical_hid_input_ownership
        body_ownership = self._input.ownership
        if existing is not None and existing is not body_ownership:
            raise Player2MultistepSessionError("P2S3_PHYSICAL_HID_OWNERSHIP_CONFLICT")

        prior_takeover = base.supervised_desktop_human_takeover_requested

        def player1_takeover_requested() -> bool:
            if self._input.player1_active:
                return True
            if prior_takeover is None:
                return False
            try:
                return bool(prior_takeover())
            except Exception:
                return True

        return replace(
            base,
            physical_hid_input_ownership=body_ownership,
            supervised_desktop_human_takeover_requested=player1_takeover_requested,
        )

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
    ) -> Player2MultistepSessionOutcome:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise Player2MultistepSessionError("P2S3_NOW_INVALID")

        # Phase 1: freshness / pending-work validation. No input lease, no
        # Registry execution and no continuity commit.
        prepared = self._reuse.prepare_turn(
            session_id=session_id,
            work_ref=work_ref,
            scene_state=scene_state,
            now_ms=now,
        )

        # Phase 2: resolve exactly which already-admitted learned skill applies
        # while Player-2 still owns no physical-HID lease. Planning is inert.
        skill_plan = plan_resident_learned_skill_dispatch(
            self._kernel,
            self._registry,
            session_id=session_id,
            work_ref=work_ref,
            current_projection=prepared.projection,
            max_candidates=max_candidates,
        )

        # Bind the canonical body to the exact same low-level InputOwnership
        # before admission. This is inert service wiring; it does not acquire or
        # dispatch input.
        body_services = self._body_services(services)

        # Phase 3: Player-1 priority admission is checked without pre-acquiring
        # the low-level body owner. The canonical DesktopActuationProduct remains
        # the sole allocator of its run-scoped Generic/Atomic/Supervised owners.
        admission = self._input.admit_player2_turn(
            now_ms=now,
            reason="p2s3_explicit_turn_admission",
        )
        self._attempt_count[session_id] = int(self._attempt_count.get(session_id, 0)) + 1
        if not admission.ok:
            return Player2MultistepSessionOutcome(
                session_id=session_id,
                work_ref=work_ref,
                status="OWNERSHIP_DENIED",
                prepared=prepared,
                skill_plan=skill_plan,
                ownership_admission=admission,
            )

        # The application owner owns admission, RunControl and terminal cleanup.
        # A rejection/exception supplies no attestation and cannot claim handback.
        dispatch = execute_resident_learned_skill_dispatch_plan(
            self._kernel,
            self._registry,
            skill_plan,
            current_projection=prepared.projection,
            services=body_services,
            execution_settings=execution_settings,
            max_steps=max_steps,
            run_timeout_ms=run_timeout_ms,
            now_ms=now,
            application_run_owner=self._application_run_owner,
        )
        turn = self._reuse.commit_prepared_turn(prepared, dispatch)
        body_check = self._input.verify_player2_turn_terminal_clean(
            run_id=dispatch.be5_result.run_id,
            cleanup_receipt=dispatch.be5_result.terminal_cleanup_receipt,
            now_ms=now,
            reason="p2s3_terminal_body_clean_verify",
        )

        status = (
            "EXECUTED_CLEAN"
            if body_check.ok and body_check.input_clean and dispatch.be5_result.execution_completed
            else "TERMINAL_CLEAN" if body_check.ok else "TERMINAL_BODY_DIRTY"
        )
        return Player2MultistepSessionOutcome(
            session_id=session_id,
            work_ref=work_ref,
            status=status,
            prepared=prepared,
            skill_plan=skill_plan,
            ownership_admission=admission,
            turn=turn,
            terminal_body_check=body_check,
        )

    def observe_player1_activity(
        self,
        *,
        now_ms: int | None = None,
        source_ref: str = "",
    ) -> Player2InputCoexistenceResult:
        return self._input.observe_player1_activity_fence(
            now_ms=now_ms,
            source_ref=source_ref,
        )

    def observe_player1_idle(
        self,
        *,
        now_ms: int | None = None,
        source_ref: str = "",
    ) -> Player2InputCoexistenceResult:
        return self._input.observe_player1_idle(
            now_ms=now_ms,
            source_ref=source_ref,
        )

    def diagnostics(self, session_id: str) -> dict[str, Any]:
        reuse = self._reuse.diagnostics(session_id)
        ownership = self._input.diagnostics()
        return {
            "schema": PLAYER2_MULTISTEP_SESSION_DIAGNOSTICS_SCHEMA,
            "contract": PLAYER2_MULTISTEP_SESSION_CONTRACT,
            "session_id": str(session_id),
            "attempt_count": int(self._attempt_count.get(session_id, 0)),
            "completed_turn_count": int(reuse.get("turn_count", 0)),
            "player1_active": bool(ownership.get("player1_active", False)),
            "player2_has_lease": bool(ownership.get("player2_has_lease", False)),
            "input_clean": bool(ownership.get("input_clean", False)),
            "canonical_body_ownership_shared": True,
            "p2s1_prepare_commit_reused": True,
            "p2s2_ownership_fence_reused": True,
            "p2s0_plan_execute_reused": True,
            "brain_action_closed_loop_reused": True,
            "canonical_product_service_reused": True,
            "hidden_replan_present": False,
            "automatic_retry": False,
            "capture_refresh_present": False,
            "provider_invocation_present": False,
            "background_loop_present": False,
            "second_scheduler_present": False,
            "second_registry_present": False,
            "second_runtime_present": False,
            "direct_brain_input_authority": False,
        }


def player2_multistep_session_authority_facts() -> dict[str, Any]:
    return {
        "schema": PLAYER2_MULTISTEP_SESSION_DIAGNOSTICS_SCHEMA,
        "contract": PLAYER2_MULTISTEP_SESSION_CONTRACT,
        "p2s1_prepare_commit_reused": True,
        "p2s2_ownership_fence_reused": True,
        "p2s0_registry_plan_execute_reused": True,
        "brain_action_closed_loop_reused": True,
        "canonical_product_service_reused": True,
        "fresh_scene_precedes_skill_plan": True,
        "skill_plan_precedes_player1_priority_fence": True,
        "plan_projection_identity_pinned": True,
        "plan_registry_root_pinned": True,
        "plan_registry_revision_pinned": True,
        "ownership_admission_precedes_execution": True,
        "ownership_admission_is_nonacquiring": True,
        "canonical_body_runtime_allocates_actual_input_owner": True,
        "runtime_service_injects_same_physical_hid_ownership": True,
        "supervised_runtime_reads_player1_takeover_fence": True,
        "player1_signal_does_not_release_foreign_runtime_owner": True,
        "terminal_body_clean_verified_after_action_attempt": True,
        "denied_admission_preserves_pending_work": True,
        "denied_admission_preserves_scene_continuity": True,
        "new_action_proposal_required_after_each_completed_turn": True,
        "strictly_newer_scene_required_after_each_completed_turn": True,
        "ownership_denial_allows_only_explicit_reprepare_of_same_pending_work": True,
        "hidden_replan_present": False,
        "automatic_retry": False,
        "capture_refresh_present": False,
        "provider_invocation_present": False,
        "background_loop_present": False,
        "second_scheduler_present": False,
        "second_registry_present": False,
        "second_runtime_present": False,
        "direct_runner_authority": False,
        "direct_brain_input_authority": False,
    }


__all__ = [
    "PLAYER2_MULTISTEP_SESSION_CONTRACT",
    "PLAYER2_MULTISTEP_SESSION_OUTCOME_SCHEMA",
    "PLAYER2_MULTISTEP_SESSION_DIAGNOSTICS_SCHEMA",
    "Player2MultistepSessionError",
    "Player2MultistepSessionOutcome",
    "Player2MultistepSessionCoordinator",
    "player2_multistep_session_authority_facts",
]
