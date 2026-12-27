from __future__ import annotations

"""Protocol-neutral adapter from one admitted external capability to the existing
candidate-only constrained goal-model provider interface.

This module deliberately knows nothing about MCP.  A detachable protocol adapter
may sit behind :class:`BoundedExternalIntegrationHost`, but Resident only sees a
host-owned provider/capability identity and an untrusted structured result.

The adapter grants no Blueprint, RuntimePlan, Runner, input, shell, or Strategy
Memory authority.  ``schema_constrained=True`` means the host-side validator
accepted exactly one structured candidate before it entered the existing higher-
model boundary; it is not a claim about how an external model generated it.
"""

from copy import deepcopy
from time import monotonic
from typing import Any, Callable, Mapping

from automation_studio.external_integration import (
    EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalInvocationRequest,
)
from automation_studio.external_integration_host import BoundedExternalIntegrationHost
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult


EXTERNAL_GOAL_MODEL_PROVIDER_ADAPTER_CONTRACT = (
    "host_owned_protocol_neutral_external_capability_to_candidate_only_constrained_goal_model_"
    "provider_exact_identity_bounded_timeout_structured_candidate_host_validation_no_recursive_"
    "input_no_blueprint_no_runtimeplan_no_runner_no_dispatch_no_shell_no_memory_write_v0_1"
)


class ExternalGoalModelProviderAdapter:
    """One exact external capability projected as a candidate-only provider."""

    bounded_provider_host_contract = EXTERNAL_GOAL_MODEL_PROVIDER_ADAPTER_CONTRACT

    def __init__(
        self,
        host: BoundedExternalIntegrationHost,
        *,
        provider_id: str,
        model_id: str,
        capability_id: str,
        candidate_validator: Callable[[Any], Mapping[str, Any]],
    ) -> None:
        self._host = host
        self._provider_id = str(provider_id or "").strip()
        self._model_id = str(model_id or "").strip()
        self._capability_id = str(capability_id or "").strip()
        self._candidate_validator = candidate_validator
        if not self._provider_id:
            raise ValueError("EXTERNAL_GOAL_MODEL_PROVIDER_ID_REQUIRED")
        if not self._model_id:
            raise ValueError("EXTERNAL_GOAL_MODEL_MODEL_ID_REQUIRED")
        if not self._capability_id:
            raise ValueError("EXTERNAL_GOAL_MODEL_CAPABILITY_ID_REQUIRED")

    def __call__(self, request: dict[str, Any]) -> ConstrainedGoalModelProviderResult:
        timeout_ms = int(request.get("timeout_ms", 0) or 0)
        result, _elapsed, timed_out, exception = self.invoke_bounded(request, timeout_ms)
        if timed_out:
            raise TimeoutError("external goal-model provider timed out")
        if exception is not None:
            raise exception
        assert isinstance(result, ConstrainedGoalModelProviderResult)
        return result

    def invoke_bounded(
        self,
        request: dict[str, Any],
        timeout_ms: int,
    ) -> tuple[ConstrainedGoalModelProviderResult | None, int, bool, Exception | None]:
        started = monotonic()
        request_id = str(request.get("request_id", "") or "").strip()
        if not request_id:
            elapsed = max(0, int((monotonic() - started) * 1000))
            return self._failed("EXTERNAL_GOAL_MODEL_REQUEST_ID_REQUIRED", request_id=""), elapsed, False, None
        try:
            invocation = self._host.invoke(
                ExternalInvocationRequest(
                    request_id=request_id,
                    run_id="resident.external_higher_model." + request_id,
                    provider_id=self._provider_id,
                    capability_id=self._capability_id,
                    invocation_purpose=EXTERNAL_INVOCATION_PURPOSE_ADVISORY,
                    arguments={
                        "model_id": self._model_id,
                        "request": deepcopy(request),
                    },
                    timeout_ms=int(timeout_ms),
                )
            )
        except Exception as exc:
            elapsed = max(0, int((monotonic() - started) * 1000))
            return None, elapsed, False, exc

        elapsed = max(0, int((monotonic() - started) * 1000))
        if invocation.error_code == "EXTERNAL_INTEGRATION_TIMEOUT":
            return None, elapsed, True, None
        if invocation.status == EXTERNAL_RESULT_INPUT_REQUIRED:
            message = invocation.input_required.message if invocation.input_required is not None else ""
            return (
                self._failed(
                    "EXTERNAL_GOAL_MODEL_INPUT_REQUIRED",
                    detail=message,
                    request_id=request_id,
                ),
                elapsed,
                False,
                None,
            )
        if invocation.task_handle is not None:
            return (
                self._failed(
                    "EXTERNAL_GOAL_MODEL_TASK_UNSUPPORTED",
                    detail=invocation.task_handle.status,
                    request_id=request_id,
                ),
                elapsed,
                False,
                None,
            )
        if invocation.status != EXTERNAL_RESULT_SUCCEEDED or invocation.is_error:
            return (
                self._failed(
                    invocation.error_code or "EXTERNAL_GOAL_MODEL_INVOCATION_FAILED",
                    detail=invocation.detail,
                    request_id=request_id,
                ),
                elapsed,
                False,
                None,
            )
        if not isinstance(invocation.structured_content, Mapping) or not invocation.structured_content:
            return (
                self._failed(
                    "EXTERNAL_GOAL_MODEL_STRUCTURED_CONTENT_REQUIRED",
                    request_id=request_id,
                ),
                elapsed,
                False,
                None,
            )
        try:
            candidate = dict(self._candidate_validator(deepcopy(invocation.structured_content)))
        except Exception as exc:
            code = str(getattr(exc, "code", "") or "EXTERNAL_GOAL_MODEL_CANDIDATE_INVALID")
            detail = str(getattr(exc, "detail", "") or str(exc))
            return self._failed(code, detail=detail, request_id=request_id), elapsed, False, None

        return (
            ConstrainedGoalModelProviderResult(
                ok=True,
                provider_id=self._provider_id,
                model_id=self._model_id,
                request_id=request_id,
                candidate=candidate,
                candidate_count=1,
                finish_reason="schema_complete",
                schema_constrained=True,
                tool_call_count=0,
                direct_execution=False,
                side_effect_performed=False,
            ),
            elapsed,
            False,
            None,
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "contract": EXTERNAL_GOAL_MODEL_PROVIDER_ADAPTER_CONTRACT,
            "provider_id": self._provider_id,
            "model_id": self._model_id,
            "capability_id": self._capability_id,
            "host": self._host.diagnostics(),
            "protocol_specific": False,
            "candidate_only": True,
            "structured_content_required": True,
            "input_required_is_terminal_failure": True,
            "task_handle_supported": False,
            "blueprint_mutation": False,
            "runtime_plan_generation": False,
            "runner_creation": False,
            "direct_input": False,
            "shell_execution": False,
            "strategy_memory_write": False,
        }

    def _failed(self, code: str, *, detail: str = "", request_id: str) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=False,
            provider_id=self._provider_id,
            model_id=self._model_id,
            request_id=request_id,
            candidate={},
            candidate_count=0,
            finish_reason="external_failure",
            schema_constrained=False,
            tool_call_count=0,
            direct_execution=False,
            side_effect_performed=False,
            error_code=str(code or "EXTERNAL_GOAL_MODEL_PROVIDER_FAILED"),
            detail=str(detail or "")[:1800],
        )


__all__ = [
    "EXTERNAL_GOAL_MODEL_PROVIDER_ADAPTER_CONTRACT",
    "ExternalGoalModelProviderAdapter",
]
