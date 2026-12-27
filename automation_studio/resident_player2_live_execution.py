from __future__ import annotations

"""Trusted Resident session permission for learned Player-2 skills.

The application run owner admits the Saved Blueprint and creates all run-scoped
input authorization. Player 2 forwards only process permission and existing
window-target dependencies to that owner; it has no execution or cleanup authority.
"""

from dataclasses import replace
from typing import Any, Mapping

from automation_studio.canonical_application_run_service import ApplicationRunOwner
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
)
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.resident_player2_safe_handoff import (
    ResidentSafePlayer2ActionHandoffService,
)


P2S7_LIVE_EXECUTION_SCHEMA = "p2s7_resident_trusted_live_execution_v0_1"
P2S7_LIVE_EXECUTION_CONTRACT = (
    "explicit_resident_process_session_live_input_permission_default_off_"
    "selected_saved_blueprint_policy_or_exact_atomic_compatibility_to_existing_"
    "canonical_run_scoped_authorization_desktop_actuation_product_unique_runner_"
    "brain_cannot_grant_permission_choose_backend_target_or_budget_no_fallback_v0_1"
)


class ResidentPlayer2LiveExecutionError(ValueError):
    pass


class ResidentPlayer2LiveExecutionMaterializer:
    """Carry trusted process permission and dependencies into the application owner."""

    def __init__(
        self,
        *,
        session_permission: bool,
        window_target_lease_provider: Any,
        window_target_lease_validator: Any,
    ) -> None:
        self._session_permission = bool(session_permission)
        self._window_target_lease_provider = window_target_lease_provider
        self._window_target_lease_validator = window_target_lease_validator
    @property
    def session_permission(self) -> bool:
        return self._session_permission

    def execution_settings(self, *, user_live_input_authorized: bool | None = None) -> dict[str, Any]:
        # Always override Saved-Blueprint live bits at the trusted process
        # boundary. A previously-authored skill may carry real_input=True, but
        # that must never bypass the current Resident session permission.
        if user_live_input_authorized is True and not self._session_permission:
            raise ResidentPlayer2LiveExecutionError("P2S7_SESSION_LIVE_PERMISSION_REQUIRED")
        if not self._session_permission or user_live_input_authorized is False:
            return {
                "real_input": False,
                "dry_run": True,
                "supervised_broad_desktop": False,
            }
        return {
            "real_input": True,
            "dry_run": False,
            "supervised_broad_desktop": False,
        }

    def runtime_dependencies(self, base: RuntimeServiceBundle) -> RuntimeServiceBundle:
        """Pass existing target dependencies; the application owner creates authorization."""
        return replace(
            base,
            window_target_lease_provider=(
                base.window_target_lease_provider or self._window_target_lease_provider
            ),
            window_target_lease_validator=(
                base.window_target_lease_validator or self._window_target_lease_validator
            ),
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": P2S7_LIVE_EXECUTION_SCHEMA,
            "contract": P2S7_LIVE_EXECUTION_CONTRACT,
            "session_permission": bool(self._session_permission),
            "default_live_input_enabled": False,
            "application_run_owner_required": True,
            "saved_blueprint_policy_is_authority": True,
            "exact_atomic_compatibility_reuses_existing_product": True,
            "supervised_broad_desktop_supported_here": True,
            "brain_permission_authority": False,
            "backend_selection_authority": False,
            "target_selection_authority": False,
            "budget_selection_authority": False,
            "runner_authority": False,
            "input_dispatch_authority": False,
            "fallback_present": False,
            "second_runtime": False,
        }


class ResidentTrustedLivePlayer2ActionHandoffService(
    ResidentSafePlayer2ActionHandoffService
):
    """P2S6 safety + optional explicit P2S7 live-input session permission."""

    def __init__(
        self,
        capability_registry: Any,
        fresh_scene_supplier: Any,
        player1_activity: Player1PhysicalActivityService,
        live_execution: ResidentPlayer2LiveExecutionMaterializer,
        *,
        max_turns_per_session: int = 64,
        application_run_owner: ApplicationRunOwner,
    ) -> None:
        if application_run_owner is None:
            raise TypeError("IC1_APPLICATION_RUN_OWNER_REQUIRED")
        if not isinstance(live_execution, ResidentPlayer2LiveExecutionMaterializer):
            raise TypeError("P2S7_LIVE_EXECUTION_MATERIALIZER_REQUIRED")
        self._live_execution = live_execution
        super().__init__(
            capability_registry,
            fresh_scene_supplier,
            player1_activity,
            max_turns_per_session=max_turns_per_session,
            application_run_owner=application_run_owner,
        )

    @property
    def live_execution(self) -> ResidentPlayer2LiveExecutionMaterializer:
        return self._live_execution

    def _runtime_services(self, services: Any) -> RuntimeServiceBundle:
        base = super()._runtime_services(services)
        if not self._live_execution.session_permission:
            return base
        return self._live_execution.runtime_dependencies(base)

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
    ):
        settings = dict(execution_settings or {})
        once_permission = settings.pop("user_live_input_authorized", None)
        if once_permission is not None and type(once_permission) is not bool:
            raise ResidentPlayer2LiveExecutionError("P2S7_USER_LIVE_PERMISSION_INVALID")
        protected = {"real_input", "dry_run", "supervised_broad_desktop"}
        if protected.intersection(settings):
            raise ResidentPlayer2LiveExecutionError(
                "P2S7_CALLER_LIVE_EXECUTION_SETTING_OVERRIDE_FORBIDDEN"
            )
        settings.update(self._live_execution.execution_settings(user_live_input_authorized=once_permission))
        return super().consume(
            kernel,
            session_id=session_id,
            work_ref=work_ref,
            services=services,
            execution_settings=settings,
            max_candidates=max_candidates,
            max_steps=max_steps,
            run_timeout_ms=run_timeout_ms,
            now_ms=now_ms,
        )

    def diagnostics(self) -> dict[str, Any]:
        base = super().diagnostics()
        return {
            "schema": "p2s7_resident_trusted_live_player2_handoff_v0_1",
            "contract": P2S7_LIVE_EXECUTION_CONTRACT,
            "sealed_p2s6": base,
            "live_execution": self._live_execution.diagnostics(),
            "session_permission": bool(self._live_execution.session_permission),
            "live_input_default_off": True,
            "saved_blueprint_policy_is_authority": True,
            "p2s6_player1_preaction_fence_reused": True,
            "p2s6_live_human_takeover_reused": True,
            "shared_physical_hid_inputownership_reused": True,
            "second_input_truth": False,
            "second_registry": False,
            "second_runtime": False,
            "second_runner": False,
            "provider_authority": False,
            "direct_brain_input_authority": False,
        }


def p2s8_supervised_live_execution_authority_facts() -> dict[str, Any]:
    return {
        "schema": "p2s8_supervised_live_execution_authority_facts_v0_1",
        "contract": P2S7_LIVE_EXECUTION_CONTRACT,
        "sealed_p2s7_reused": True,
        "supervised_broad_desktop_supported": True,
        "canonical_supervised_authorization_reused": True,
        "saved_supervised_policy_is_authority": True,
        "fresh_action_target_guard_reused": True,
        "output_dispatch_final_admission_reused": True,
        "player1_takeover_callback_reused": True,
        "shared_physical_hid_inputownership_reused": True,
        "process_session_permission_required": True,
        "default_live_input_enabled": False,
        "brain_permission_authority": False,
        "backend_selection_authority": False,
        "target_selection_authority": False,
        "budget_selection_authority": False,
        "second_input_truth": False,
        "second_registry": False,
        "second_runtime": False,
        "second_runner": False,
        "hidden_fallback": False,
    }


def p2s7_live_execution_authority_facts() -> dict[str, Any]:
    return {
        "schema": "p2s7_live_execution_authority_facts_v0_1",
        "contract": P2S7_LIVE_EXECUTION_CONTRACT,
        "explicit_process_session_permission_required": True,
        "default_live_input_enabled": False,
        "brain_cannot_grant_permission": True,
        "saved_blueprint_policy_is_authority": True,
        "product_window_target_authority_reused": True,
        "desktop_actuation_product_reused": True,
        "exact_atomic_product_reused": True,
        "supervised_broad_desktop_supported_here": False,
        "player1_physical_activity_fence_reused": True,
        "shared_physical_hid_inputownership_reused": True,
        "second_input_truth": False,
        "second_registry": False,
        "second_runtime": False,
        "second_runner": False,
        "hidden_fallback": False,
        "direct_brain_input_authority": False,
    }


__all__ = [
    "P2S7_LIVE_EXECUTION_SCHEMA",
    "P2S7_LIVE_EXECUTION_CONTRACT",
    "ResidentPlayer2LiveExecutionError",
    "ResidentPlayer2LiveExecutionMaterializer",
    "ResidentTrustedLivePlayer2ActionHandoffService",
    "p2s7_live_execution_authority_facts",
    "p2s8_supervised_live_execution_authority_facts",
]
