from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import time
from typing import Any, Callable, Iterable

from automation_studio.deterministic_desktop_operator import (
    DesktopOperatorContractError,
    DesktopOperatorResolutionResult,
    DeterministicTargetResolutionService,
    normalize_desktop_operator_profile,
    normalize_environment_goal_request,
)

APPROVED_TARGET_PREPARATION_SCHEMA = "approved_target_preparation_snapshot_v0_1"
APPROVED_TARGET_PREPARATION_CONTRACT = (
    "operator_armed_allowlisted_application_id_host_owned_prepare_environment_"
    "deterministic_signed_binding_no_arbitrary_shell_no_input_unique_runner_v0_1"
)

PrepareEnvironment = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
WINDOWS_COMPUTER_USE_APPLICATIONS = ("windows_calculator", "windows_notepad")


def prepare_windows_computer_use_application(request, _profile):
    """Resolve or open only built-in application identities under the P5 grant."""
    from automation_studio.canonical_post_p_services import _window_environment
    from automation_studio.services.window_service import WindowService

    application_id = request["target"]["application_id"]
    if application_id not in WINDOWS_COMPUTER_USE_APPLICATIONS:
        raise ValueError("APPROVED_APPLICATION_ID_NOT_ALLOWLISTED")
    windows = WindowService()

    def matches(item):
        process = item["process_name"].casefold()
        if application_id == "windows_notepad":
            return process == "notepad.exe"
        return process in {"calc.exe", "calculatorapp.exe"} or (
            process == "applicationframehost.exe" and item["class_name"] == "ApplicationFrameWindow"
            and item["title"].casefold() in {"calculator", "计算器"}
        )

    def observed():
        environment = _window_environment(windows)
        environment["windows"] = [item for item in environment["windows"] if item["available"] and matches(item)]
        return environment

    result = observed()
    if result["windows"]:
        return result
    target = ("ms-calculator:" if application_id == "windows_calculator"
              else str(Path(os.environ["SystemRoot"]) / "System32" / "notepad.exe"))
    os.startfile(target)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not result["windows"]:
        time.sleep(0.05)
        result = observed()
    return result


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


class ApprovedApplicationTargetResolutionService(DeterministicTargetResolutionService):
    """Materialize one narrowly approved application target before resolution.

    The standard RuntimePlan Runner still owns invocation order.  This service
    only admits an exact ``application_id`` from a host-owned allowlist, requires
    an operator-armed run when the profile requests manual approval, asks one
    injected host callback to prepare the target, and then signs the resulting
    binding through the normal deterministic resolver.

    No executable path, argv, shell command, PowerShell, Python source or input
    backend is accepted by this interface.
    """

    def __init__(
        self,
        environment_snapshot: dict[str, Any] | None = None,
        *,
        prepare_environment: PrepareEnvironment,
        approved_application_ids: Iterable[str],
        operator_armed: bool,
        approval_id: str = "",
        issuer_id: str = "",
        clock_ns: Callable[[], int] | None = None,
    ) -> None:
        super().__init__(environment_snapshot, clock_ns=clock_ns, **({"issuer_id": issuer_id} if issuer_id else {}))
        self._prepare_environment = prepare_environment
        self._approved_application_ids = frozenset(
            _stable_text(item) for item in approved_application_ids if _stable_text(item)
        )
        self._operator_armed = bool(operator_armed)
        self._approval_id = _stable_text(approval_id)
        self._active_request: dict[str, Any] = {}
        self._active_profile: dict[str, Any] = {}
        self._preparation_attempts: list[dict[str, Any]] = []
        self._last_preparation_error: tuple[str, str] | None = None

    @property
    def approved_target_preparation_enabled(self) -> bool:
        return True

    @property
    def shell_enabled(self) -> bool:
        return False

    @property
    def input_enabled(self) -> bool:
        return False

    @property
    def dispatch_enabled(self) -> bool:
        # This flag continues to mean arbitrary action dispatch.  The narrowly
        # typed target-preparation capability is reported separately.
        return False

    def is_strategy_materialized(self, strategy: str) -> bool:
        return strategy == "approved_application_launch" or super().is_strategy_materialized(strategy)

    def _attempt_strategy(
        self, strategy: str, target: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        if strategy != "approved_application_launch":
            return super()._attempt_strategy(strategy, target)

        application_id = _stable_text(target.get("application_id"))
        if not application_id or application_id not in self._approved_application_ids:
            detail = f"approved_application_id_not_allowlisted:{application_id or '<empty>'}"
            self._last_preparation_error = (
                "APPROVED_APPLICATION_ID_NOT_ALLOWLISTED",
                detail,
            )
            self._preparation_attempts.append(
                {
                    "application_id": application_id,
                    "ok": False,
                    "detail": detail,
                    "approval_id": self._approval_id,
                }
            )
            return None, detail

        request = deepcopy(self._active_request)
        profile = deepcopy(self._active_profile)
        if request.get("side_effect_policy") != "LAUNCH_APPLICATION":
            detail = "approved_application_launch_requires_LAUNCH_APPLICATION_policy"
            self._last_preparation_error = (
                "APPROVED_APPLICATION_LAUNCH_POLICY_REQUIRED",
                detail,
            )
            return None, detail
        if profile.get("manual_approval_required_for_launch", True) and not self._operator_armed:
            detail = "operator_arm_required_for_approved_application_launch"
            self._last_preparation_error = (
                "APPROVED_APPLICATION_OPERATOR_ARM_REQUIRED",
                detail,
            )
            return None, detail

        try:
            environment = self._prepare_environment(request, profile)
        except Exception as exc:  # host boundary; preserve structured failure
            detail = f"{type(exc).__name__}: {exc}"
            self._last_preparation_error = (
                "APPROVED_APPLICATION_PREPARATION_FAILED",
                detail,
            )
            self._preparation_attempts.append(
                {
                    "application_id": application_id,
                    "ok": False,
                    "detail": detail,
                    "approval_id": self._approval_id,
                }
            )
            return None, f"approved_application_preparation_failed:{detail}"
        if not isinstance(environment, dict):
            detail = "prepare_environment must return a mapping"
            self._last_preparation_error = (
                "APPROVED_APPLICATION_PREPARATION_INVALID",
                detail,
            )
            return None, detail

        self.replace_environment_snapshot(environment)
        selected, detail = self._window_rebind(target)
        ok = selected is not None
        self._preparation_attempts.append(
            {
                "application_id": application_id,
                "ok": ok,
                "detail": detail,
                "approval_id": self._approval_id,
                "environment_identity": _stable_text(environment.get("environment_identity")),
            }
        )
        if not ok:
            self._last_preparation_error = (
                "APPROVED_APPLICATION_TARGET_NOT_OBSERVED",
                detail,
            )
            return None, f"approved_application_launch:{detail}"
        selected = deepcopy(selected)
        selected["application_id"] = application_id
        selected["approved_launch"] = True
        selected["approval_id"] = self._approval_id
        return selected, f"approved application prepared; {detail}"

    def resolve(
        self,
        request_value: Any,
        profile_value: Any,
        *,
        run_id: str = "",
        invocation_id: str = "",
        node_id: str = "",
    ) -> DesktopOperatorResolutionResult:
        try:
            self._active_request = normalize_environment_goal_request(request_value)
            self._active_profile = normalize_desktop_operator_profile(profile_value)
        except DesktopOperatorContractError as exc:
            return DesktopOperatorResolutionResult(
                ok=False,
                error_code=str(exc).split(":", 1)[0],
                detail=str(exc),
            )
        preferred = list(self._active_request.get("preferred_strategies", []) or [])
        launch_requested = bool(
            preferred and preferred[0] == "approved_application_launch"
        )
        if launch_requested:
            application_id = _stable_text(
                self._active_request.get("target", {}).get("application_id")
            )
            if application_id not in self._approved_application_ids:
                self._active_request = {}
                self._active_profile = {}
                return DesktopOperatorResolutionResult(
                    ok=False,
                    error_code="APPROVED_APPLICATION_ID_NOT_ALLOWLISTED",
                    detail=(
                        "approved_application_id_not_allowlisted:"
                        f"{application_id or '<empty>'}"
                    ),
                )
            if not self._operator_armed:
                self._active_request = {}
                self._active_profile = {}
                return DesktopOperatorResolutionResult(
                    ok=False,
                    error_code="APPROVED_APPLICATION_OPERATOR_ARM_REQUIRED",
                    detail="operator_arm_required_for_approved_application_launch",
                )
            if self._active_request.get("side_effect_policy") != "LAUNCH_APPLICATION":
                self._active_request = {}
                self._active_profile = {}
                return DesktopOperatorResolutionResult(
                    ok=False,
                    error_code="APPROVED_APPLICATION_LAUNCH_POLICY_REQUIRED",
                    detail="approved_application_launch_requires_LAUNCH_APPLICATION_policy",
                )
            if self._active_profile.get("manual_approval_required_for_launch") is not True:
                self._active_request = {}
                self._active_profile = {}
                return DesktopOperatorResolutionResult(
                    ok=False,
                    error_code="APPROVED_APPLICATION_MANUAL_APPROVAL_POLICY_REQUIRED",
                    detail="manual_approval_required_for_launch must be true",
                )
            if "approved_application_launch" not in self._active_profile["strategy_allowlist"]:
                self._active_request = {}
                self._active_profile = {}
                return DesktopOperatorResolutionResult(
                    ok=False, error_code="APPROVED_APPLICATION_STRATEGY_NOT_ALLOWED",
                    detail="saved DesktopOperatorProfile does not allow approved_application_launch",
                )
            # Initial target preparation is exact and fail-closed.  Do not
            # silently fall through to window_rebind/known_binding when the
            # approved launch callback fails.
            self._active_profile["strategy_allowlist"] = [
                "approved_application_launch"
            ]
            self._active_profile["max_attempts"] = 1
        self._last_preparation_error = None
        try:
            result = super().resolve(
                self._active_request,
                self._active_profile,
                run_id=run_id,
                invocation_id=invocation_id,
                node_id=node_id,
            )
        finally:
            self._active_request = {}
            self._active_profile = {}
        if not result.ok and self._last_preparation_error is not None:
            code, detail = self._last_preparation_error
            result = DesktopOperatorResolutionResult(
                ok=False,
                binding=result.binding,
                ready_receipt=result.ready_receipt,
                health_snapshot=result.health_snapshot,
                attempts=result.attempts,
                error_code=code,
                detail=detail,
            )
        return result

    def snapshot(self) -> dict[str, Any]:
        base = super().snapshot()
        base.update(
            {
                "preparation_schema": APPROVED_TARGET_PREPARATION_SCHEMA,
                "preparation_contract": APPROVED_TARGET_PREPARATION_CONTRACT,
                "approved_application_ids": sorted(self._approved_application_ids),
                "operator_armed": self._operator_armed,
                "approval_id": self._approval_id,
                "approved_target_preparation_enabled": True,
                "arbitrary_shell_enabled": False,
                "real_input": False,
                "preparation_attempts": deepcopy(self._preparation_attempts),
            }
        )
        return base


__all__ = [
    "APPROVED_TARGET_PREPARATION_SCHEMA",
    "APPROVED_TARGET_PREPARATION_CONTRACT",
    "PrepareEnvironment",
    "ApprovedApplicationTargetResolutionService",
]
