from __future__ import annotations

"""Fresh Resident observation for the learned Player-2 body.

ResidentApplicationHost owns the observation yield and terminal reentry through
its normal application-run lifecycle. This adapter only obtains the fresh scene
and forwards the same owner to Player 2.
"""

from dataclasses import replace
from typing import Any, Callable, Mapping

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryRepository,
)
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.resident_player2_live_execution import (
    ResidentPlayer2LiveExecutionMaterializer,
    ResidentTrustedLivePlayer2ActionHandoffService,
)


P2S9_SINGLE_CAPTURE_HANDOFF_SCHEMA = (
    "p2s9_resident_observation_yield_single_capture_handoff_v0_1"
)
P2S9_SINGLE_CAPTURE_HANDOFF_CONTRACT = (
    "one_fresh_resident_scene_then_existing_resident_environment_active_task_yield_"
    "through_application_run_owner_handback_only_after_confirmed_terminal_cleanup_"
    "single_capture_authority_no_second_capture_runner_runtime_scheduler_or_retry_v0_1"
)


class ResidentPlayer2SingleCaptureHandoffError(RuntimeError):
    pass


class ResidentSingleCapturePlayer2ActionHandoffService(
    ResidentTrustedLivePlayer2ActionHandoffService
):
    """P2S8 trusted live handoff + existing Resident observation ownership yield."""

    def __init__(
        self,
        capability_registry: LearnedCapabilityRegistryRepository,
        fresh_scene_supplier: Callable[[], Any],
        player1_activity: Player1PhysicalActivityService,
        live_execution: ResidentPlayer2LiveExecutionMaterializer,
        *,
        application_run_owner: ApplicationRunOwner,
        max_turns_per_session: int = 64,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        if not callable(fresh_scene_supplier):
            raise TypeError("P2S9_FRESH_SCENE_SUPPLIER_REQUIRED")
        self._observation_timestamp_bridge_count = 0

        def fresh_scene() -> Any:
            observed = fresh_scene_supplier()
            if not self._observation_is_usable(observed):
                return observed
            return self._bridge_observation_timestamp(observed)

        # ResidentApplicationHost.submit owns the yield after reservation, and its
        # terminal sequence owns safe re-entry. P2 must never resume a quarantined
        # body or perform a second capture handoff around that sequence.
        super().__init__(
            capability_registry, fresh_scene, player1_activity, live_execution,
            application_run_owner=application_run_owner,
            max_turns_per_session=max_turns_per_session,
        )

    @staticmethod
    def _observation_is_usable(value: Any) -> bool:
        if hasattr(value, "ok") and hasattr(value, "scene_state"):
            scene = getattr(value, "scene_state")
            return bool(getattr(value, "ok")) and isinstance(scene, Mapping) and bool(scene)
        if isinstance(value, Mapping):
            if "scene_state" in value or "ok" in value:
                scene = value.get("scene_state", {})
                return bool(value.get("ok", bool(scene))) and isinstance(
                    scene, Mapping
                ) and bool(scene)
            return bool(value)
        return False

    def _bridge_observation_timestamp(self, value: Any) -> Any:
        if hasattr(value, "ok") and hasattr(value, "scene_state"):
            scene_raw = getattr(value, "scene_state")
            if not isinstance(scene_raw, Mapping):
                return value
            scene = dict(scene_raw)
            existing = int(scene.get("observed_at_ms", 0) or 0)
            envelope = int(getattr(value, "observed_at_ms", 0) or 0)
            if existing <= 0 and envelope > 0:
                scene["observed_at_ms"] = envelope
                self._observation_timestamp_bridge_count += 1
                try:
                    # Preserve the ResidentObservationResult envelope contract.
                    # P2S5 already accepts this object shape and reads
                    # .ok/.scene_state/.reason. Converting it to a plain mapping
                    # here would silently change the supplier ABI.
                    return replace(value, scene_state=scene)
                except Exception as exc:
                    self._last_error = (
                        f"P2S9_OBSERVATION_TIMESTAMP_BRIDGE_FAILED:"
                        f"{type(exc).__name__}:{exc}"
                    )[:1200]
                    raise ResidentPlayer2SingleCaptureHandoffError(
                        self._last_error
                    ) from exc
            return value

        if isinstance(value, Mapping) and "scene_state" in value:
            payload = dict(value)
            scene_raw = payload.get("scene_state")
            if not isinstance(scene_raw, Mapping):
                return value
            scene = dict(scene_raw)
            existing = int(scene.get("observed_at_ms", 0) or 0)
            envelope = int(payload.get("observed_at_ms", 0) or 0)
            if existing <= 0 and envelope > 0:
                scene["observed_at_ms"] = envelope
                self._observation_timestamp_bridge_count += 1
            payload["scene_state"] = scene
            return payload

        return value

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": P2S9_SINGLE_CAPTURE_HANDOFF_SCHEMA,
            "contract": P2S9_SINGLE_CAPTURE_HANDOFF_CONTRACT,
            "sealed_p2s8": super().diagnostics(),
            "observation_timestamp_bridge_count": self._observation_timestamp_bridge_count,
            "observation_handoff_owner": "ResidentApplicationHost",
            "product_run_owner": "CanonicalApplicationRunService",
            "capture_producer_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "scheduler_authority": False,
            "automatic_retry": False,
            "second_capture_producer": False,
            "second_runtime": False,
            "second_runner": False,
        }


def p2s9_single_capture_handoff_authority_facts() -> dict[str, Any]:
    return {
        "schema": "p2s9_single_capture_handoff_authority_facts_v0_1",
        "contract": P2S9_SINGLE_CAPTURE_HANDOFF_CONTRACT,
        "sealed_p2s8_reused": True,
        "fresh_scene_before_yield": True,
        "existing_resident_active_task_handoff_reused": True,
        "player2_body_starts_after_observation_quiesced": True,
        "terminal_handback_requires_confirmed_cleanup": True,
        "low_frequency_resume_owned_by_resident_environment_context": True,
        "capture_producer_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
        "automatic_retry": False,
        "second_capture_producer": False,
        "second_registry": False,
        "second_runtime": False,
        "second_runner": False,
    }


__all__ = [
    "P2S9_SINGLE_CAPTURE_HANDOFF_SCHEMA",
    "P2S9_SINGLE_CAPTURE_HANDOFF_CONTRACT",
    "ResidentPlayer2SingleCaptureHandoffError",
    "ResidentSingleCapturePlayer2ActionHandoffService",
    "p2s9_single_capture_handoff_authority_facts",
]
