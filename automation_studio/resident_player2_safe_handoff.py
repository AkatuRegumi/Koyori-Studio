from __future__ import annotations

"""P2S6 safe Resident materialization of the sealed P2S5 handoff.

This composition owns one shared physical-HID InputOwnership, one sealed P2S2
coexistence coordinator, and one sealed P2S5 Resident action handoff.  Before
each action it projects the read-only Player-1 physical activity source into the
P2S2 fence.  During supervised canonical execution it also exposes the same
activity source through RuntimeServiceBundle.human_takeover_requested.

Unknown Player-1 state is treated exactly like active for safety.  The service
does not create a second input truth, scheduler, Runner, Registry or provider
path.
"""

from dataclasses import replace
import time
from typing import Any, Mapping

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.input_ownership import InputOwnership
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.player1_physical_activity import (
    STATE_IDLE,
    Player1PhysicalActivityService,
)
from automation_studio.player2_input_coexistence import (
    Player2InputCoexistenceCoordinator,
)
from automation_studio.player2_resident_action_handoff import (
    FreshSceneSupplier,
    Player2ResidentActionHandoffOutcome,
    Player2ResidentActionHandoffService,
)


P2S6_RESIDENT_SAFE_HANDOFF_SCHEMA = "p2s6_resident_safe_player2_handoff_v0_1"
P2S6_RESIDENT_SAFE_HANDOFF_CONTRACT = (
    "p2s6_normal_resident_materialization_one_shared_physical_hid_inputownership_"
    "readonly_player1_noninjected_activity_to_p2s2_preaction_fence_and_supervised_runtime_"
    "takeover_callback_unknown_fail_closed_sealed_p2s5_p2s4_p2s3_chain_no_second_input_truth_"
    "scheduler_runner_registry_provider_or_direct_brain_input_authority_v0_1"
)


class ResidentSafePlayer2ActionHandoffService(Player2ResidentActionHandoffService):
    """Install Player-1 activity safety around the sealed P2S5 service."""

    def __init__(
        self,
        capability_registry: LearnedCapabilityRegistryRepository,
        fresh_scene_supplier: FreshSceneSupplier,
        player1_activity: Player1PhysicalActivityService,
        *,
        max_turns_per_session: int = 64,
        application_run_owner: ApplicationRunOwner,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        if not isinstance(player1_activity, Player1PhysicalActivityService):
            raise TypeError("P2S6_PLAYER1_ACTIVITY_SERVICE_REQUIRED")
        self._player1_activity = player1_activity
        owner = application_run_owner
        self._ownership = owner.physical_hid_input_ownership
        self._last_activity_snapshot: dict[str, Any] = {}
        self._preaction_activity_checks = 0
        self._live_takeover_checks = 0

        def cancel_player2(_reason: str) -> bool:
            # Acknowledge only the legacy P2S2 lease fence (it executes no body).
            # This boolean cannot confirm application-run cancellation. Canonical
            # bodies use supervised human_takeover_requested and their exact
            # application RunControl/cleanup receipt, never this callback.
            return bool(coexistence.player2_has_lease)

        def release_player2_input(reason: str) -> bool:
            owner = self._ownership.current_owner
            if owner is None:
                return self._ownership.clean
            if not coexistence.player2_has_lease:
                # A canonical body owns its own physical cleanup. The legacy
                # P2 lease callback may never clear another run's bookkeeping.
                return False
            return bool(self._ownership.release_owner(owner, str(reason or "p2s6_release")))

        coexistence = Player2InputCoexistenceCoordinator(
            self._ownership,
            cancel_player2=cancel_player2,
            release_player2_input=release_player2_input,
            handback_quiet_ms=0,
        )
        def observed_scene():
            scene = fresh_scene_supplier()
            # Observation can take time. Check the original Player-1 fence
            # after it, immediately before the P2 planning/body admission.
            self._sync_preaction_player1_fence(now_ms=self._player1_activity.snapshot().sampled_at_ms)
            return scene

        super().__init__(
            capability_registry,
            coexistence,
            observed_scene,
            max_turns_per_session=max_turns_per_session,
            application_run_owner=owner,
        )

    @property
    def physical_hid_input_ownership(self) -> InputOwnership:
        return self._ownership

    @property
    def player1_activity(self) -> Player1PhysicalActivityService:
        return self._player1_activity

    def _sync_preaction_player1_fence(self, *, now_ms: int) -> dict[str, Any]:
        snapshot = self._player1_activity.snapshot()
        payload = snapshot.to_dict()
        self._last_activity_snapshot = payload
        self._preaction_activity_checks += 1
        if snapshot.state == STATE_IDLE:
            if self.input_coexistence.player1_active:
                self.input_coexistence.observe_player1_idle(
                    now_ms=now_ms,
                    source_ref="p2s6_player1_activity_idle",
                )
        else:
            # ACTIVE and UNKNOWN are both fail-closed.  Unknown telemetry must
            # never be interpreted as human-idle.
            self.input_coexistence.observe_player1_activity_fence(
                now_ms=now_ms,
                source_ref=f"p2s6_player1_activity_{snapshot.state.lower()}",
            )
        return payload

    def _runtime_services(self, services: Any) -> RuntimeServiceBundle:
        if services is None:
            base = RuntimeServiceBundle()
        elif isinstance(services, RuntimeServiceBundle):
            base = services
        else:
            raise TypeError("P2S6_RUNTIME_SERVICE_BUNDLE_REQUIRED")

        prior_takeover = base.supervised_desktop_human_takeover_requested

        def takeover_requested() -> bool:
            self._live_takeover_checks += 1
            if self._player1_activity.takeover_requested():
                return True
            if prior_takeover is None:
                return False
            try:
                return bool(prior_takeover())
            except Exception:
                # An existing takeover signal failing is safety-significant.
                return True

        return replace(
            base,
            supervised_desktop_human_takeover_requested=takeover_requested,
        )

    def consume(
        self,
        kernel: Any,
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
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if now <= 0:
            raise ValueError("P2S6_NOW_INVALID")
        return super().consume(
            kernel,
            session_id=session_id,
            work_ref=work_ref,
            services=self._runtime_services(services),
            execution_settings=execution_settings,
            max_candidates=max_candidates,
            max_steps=max_steps,
            run_timeout_ms=run_timeout_ms,
            now_ms=now,
        )

    def diagnostics(self) -> dict[str, Any]:
        base = super().diagnostics()
        activity = self._player1_activity.snapshot().to_dict()
        return {
            "schema": P2S6_RESIDENT_SAFE_HANDOFF_SCHEMA,
            "contract": P2S6_RESIDENT_SAFE_HANDOFF_CONTRACT,
            "sealed_p2s5": base,
            "player1_activity": activity,
            "last_preaction_activity_snapshot": dict(self._last_activity_snapshot),
            "preaction_activity_check_count": int(self._preaction_activity_checks),
            "live_takeover_check_count": int(self._live_takeover_checks),
            "shared_physical_hid_input_clean": bool(self._ownership.clean),
            "shared_physical_hid_input_owner": self._ownership.current_owner or "",
            "unknown_player1_state_blocks_player2": True,
            "injected_input_ignored_by_player1_source": True,
            "preaction_p2s2_fence_reused": True,
            "supervised_runtime_takeover_callback_reused": True,
            "second_input_truth": False,
            "second_registry": False,
            "second_runtime": False,
            "second_runner": False,
            "provider_invocation_owned_here": False,
            "direct_brain_input_authority": False,
            "background_scheduler_present": False,
        }


def p2s6_resident_safe_handoff_authority_facts() -> dict[str, Any]:
    return {
        "schema": "p2s6_resident_safe_handoff_authority_facts_v0_1",
        "contract": P2S6_RESIDENT_SAFE_HANDOFF_CONTRACT,
        "sealed_p2s5_reused": True,
        "sealed_p2s2_reused": True,
        "one_shared_physical_hid_inputownership": True,
        "player1_activity_read_only": True,
        "unknown_player1_state_blocks_player2": True,
        "injected_input_ignored": True,
        "preaction_fence_and_live_takeover_share_same_activity_source": True,
        "second_input_truth": False,
        "second_registry": False,
        "second_runtime": False,
        "second_runner": False,
        "provider_authority": False,
        "direct_brain_input_authority": False,
        "background_scheduler_present": False,
    }


__all__ = [
    "P2S6_RESIDENT_SAFE_HANDOFF_SCHEMA",
    "P2S6_RESIDENT_SAFE_HANDOFF_CONTRACT",
    "ResidentSafePlayer2ActionHandoffService",
    "p2s6_resident_safe_handoff_authority_facts",
]
