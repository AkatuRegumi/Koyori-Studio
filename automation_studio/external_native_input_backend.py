from __future__ import annotations

"""External-native OutputTransport backend.

DA4 bridges Koyori's existing process-isolated ExternalIntegrationHost into the
canonical DesktopActuation/InputService authority without giving MCP/plugins a
second Runner, Blueprint authority, shell authority, or physical-HID fallback.

The OutputTransport names one exact host-admitted provider/capability pair in
its settings.  Runtime action arguments come from the authored
``external_capability_invoke`` action node.  Invocation is bounded, process
isolated, explicit, and fail-closed.
"""

from datetime import datetime, timezone
from typing import Any, Mapping
import time

from automation_studio.external_integration import (
    EXTERNAL_INVOCATION_AUTHORITY_CANONICAL_OUTPUT_DISPATCH,
    EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION,
    EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE,
    EXTERNAL_RESULT_SUCCEEDED,
    ExternalInvocationAuthority,
    ExternalInvocationRequest,
)
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    create_default_bounded_external_integration_host,
)
from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_ISSUED,
    transition_output_dispatch_lifecycle,
)
from automation_studio.services.input_service import (
    InputBackend,
    InputRequest,
    InputResult,
    _run_dispatch_final_admission,
)


EXTERNAL_NATIVE_CAPABILITY_BACKEND = "external_native_capability"
EXTERNAL_NATIVE_INVOKE_ACTION = "external_capability_invoke"
EXTERNAL_NATIVE_DISPATCH_SCHEMA = "external_native_capability_dispatch_v0_1"
EXTERNAL_NATIVE_DISPATCH_CONTRACT = (
    "explicit_output_transport_to_host_admitted_external_capability_process_isolated_"
    "bounded_no_fallback_no_runner_authority_v0_1"
)


class ExternalNativeOutputError(RuntimeError):
    pass


def _settings(metadata: Mapping[str, Any]) -> dict[str, Any]:
    raw = metadata.get("output_transport_settings", {}) if isinstance(metadata, Mapping) else {}
    return dict(raw) if isinstance(raw, Mapping) else {}


def _bounded_timeout_ms(value: Any, *, default: int = 30_000) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = int(default)
    if parsed < 1 or parsed > 120_000:
        raise ExternalNativeOutputError("EXTERNAL_NATIVE_TIMEOUT_INVALID")
    return parsed


class ExternalNativeCapabilityInputBackend(InputBackend):
    name = EXTERNAL_NATIVE_CAPABILITY_BACKEND
    description = (
        "Invoke one exact host-admitted external capability through the existing "
        "process-isolated ExternalIntegrationHost. Supports MCP/plugin adapters; "
        "never falls back to OS/HID input."
    )
    dry_run = False
    background = True
    cursor_seized = False
    requires_admin = False
    supports_mouse = False
    supports_keyboard = False
    supports_drag = False
    supports_scroll = False
    supports_text = False
    supports_hotkey = False
    supports_window_handle = False
    supported_actions = (EXTERNAL_NATIVE_INVOKE_ACTION,)
    requires_foreground = False
    risk_level = "controlled_external_side_effect"
    actuation_authority_class = "external_native"
    actuation_ownership_domain = "external_capability"
    actuation_target_scope = "external_capability"

    def __init__(
        self,
        external_integration_host: BoundedExternalIntegrationHost | None = None,
    ) -> None:
        self.external_integration_host = (
            external_integration_host
            if external_integration_host is not None
            else create_default_bounded_external_integration_host()
        )

    def preflight_transport_settings(self, settings: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(settings or {})
        provider_id = str(data.get("provider_id", "") or "").strip()
        capability_id = str(data.get("capability_id", "") or "").strip()
        timeout_ms = _bounded_timeout_ms(data.get("timeout_ms", 30_000))
        purpose = data.get("invocation_purpose", EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION)
        if purpose not in (EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION, EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE):
            raise ExternalNativeOutputError("EXTERNAL_NATIVE_INVOCATION_PURPOSE_INVALID")
        if not provider_id:
            raise ExternalNativeOutputError("EXTERNAL_NATIVE_PROVIDER_ID_REQUIRED")
        if not capability_id:
            raise ExternalNativeOutputError("EXTERNAL_NATIVE_CAPABILITY_ID_REQUIRED")
        policy = self.external_integration_host.capability_policy_snapshot(
            provider_id,
            capability_id,
        )
        if not policy:
            raise ExternalNativeOutputError(
                f"EXTERNAL_NATIVE_CAPABILITY_NOT_ADMITTED:{provider_id}:{capability_id}"
            )
        if not bool(policy.get("allow_invoke", False)):
            raise ExternalNativeOutputError(
                f"EXTERNAL_NATIVE_CAPABILITY_INVOKE_DENIED:{provider_id}:{capability_id}"
            )
        return {
            "provider_id": provider_id,
            "capability_id": capability_id,
            "timeout_ms": timeout_ms,
            "invocation_purpose": purpose,
            "external_name": str(policy.get("external_name", "") or ""),
            "side_effect_class": str(policy.get("side_effect_class", "") or ""),
            "adapter_id": str(policy.get("adapter_id", "") or ""),
            "policy_admitted": True,
            "invoke_allowed": True,
        }

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        metadata = dict(request.metadata or {})
        dispatch_meta: dict[str, Any] = {
            "schema": EXTERNAL_NATIVE_DISPATCH_SCHEMA,
            "contract": EXTERNAL_NATIVE_DISPATCH_CONTRACT,
            "action": str(request.action or ""),
            "background": True,
            "cursor_seized": False,
            "fallback_policy": "none",
            "host_contract": str(getattr(self.external_integration_host, "contract", "") or ""),
        }
        metadata["external_native_capability"] = dispatch_meta

        if request.action != EXTERNAL_NATIVE_INVOKE_ACTION:
            return self._failure(
                request,
                metadata,
                started,
                f"EXTERNAL_NATIVE_ACTION_UNSUPPORTED:{request.action}",
            )

        try:
            target = self.preflight_transport_settings(_settings(metadata))
        except Exception as exc:
            return self._failure(
                request,
                metadata,
                started,
                f"EXTERNAL_NATIVE_PREFLIGHT_FAILED:{type(exc).__name__}:{exc}",
            )
        dispatch_meta.update(target)

        arguments_raw = metadata.get("external_native_arguments", {})
        if not isinstance(arguments_raw, Mapping):
            return self._failure(
                request,
                metadata,
                started,
                "EXTERNAL_NATIVE_ARGUMENTS_NOT_OBJECT",
            )
        arguments = dict(arguments_raw)
        run_id = str(metadata.get("run_id", "") or "").strip()
        request_id = str(
            metadata.get("dispatch_id", metadata.get("input_dispatch_id", "")) or ""
        ).strip()
        if not request_id:
            request_id = f"external-native:{time.monotonic_ns()}"
        dispatch_meta["request_id"] = request_id
        dispatch_meta["run_id"] = run_id
        dispatch_meta["arguments_keys"] = sorted(str(key) for key in arguments)

        rejection = _run_dispatch_final_admission(request, metadata)
        if rejection is not None:
            reason = str(rejection.get("reason", "final admission rejected") or "final admission rejected")
            return self._failure(
                request,
                metadata,
                started,
                f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{reason}",
                fallback_chain=["exact pre-issue final admission cancelled external invocation"],
            )

        final_admission = metadata.get("output_dispatch_final_admission", {})
        # Application restrictions wrap the canonical fact; their own verdict
        # cannot supply the schema or contract required for actuation.
        canonical_admission = final_admission.get("underlying_final_admission", final_admission)
        purpose = target["invocation_purpose"]
        invocation_authority = ExternalInvocationAuthority.zero()
        if purpose == EXTERNAL_INVOCATION_PURPOSE_AUTHORIZED_ACTUATION:
            invocation_authority = ExternalInvocationAuthority(
                authority_class=EXTERNAL_INVOCATION_AUTHORITY_CANONICAL_OUTPUT_DISPATCH,
                admitted=bool(final_admission.get("admitted", False) and canonical_admission.get("admitted", False)),
                source_schema=str(canonical_admission.get("schema_version", "") or ""),
                source_contract=str(canonical_admission.get("contract", "") or ""),
                source_ref=request_id,
            )
        dispatch_meta["invocation_authority"] = invocation_authority.to_dict()

        try:
            result = self.external_integration_host.invoke(
                ExternalInvocationRequest(
                    request_id=request_id,
                    run_id=run_id,
                    provider_id=target["provider_id"],
                    capability_id=target["capability_id"],
                    invocation_purpose=purpose,
                    arguments=arguments,
                    timeout_ms=int(target["timeout_ms"]),
                    authority=invocation_authority,
                )
            )
        except Exception as exc:
            return self._failure(
                request,
                metadata,
                started,
                f"EXTERNAL_NATIVE_INVOCATION_EXCEPTION:{type(exc).__name__}:{exc}",
            )

        result_payload = result.to_dict() if hasattr(result, "to_dict") else {}
        dispatch_meta["invocation_result"] = result_payload
        if str(getattr(result, "status", "") or "") != EXTERNAL_RESULT_SUCCEEDED or bool(
            getattr(result, "is_error", False)
        ):
            error_code = str(getattr(result, "error_code", "") or "EXTERNAL_NATIVE_INVOCATION_FAILED")
            detail = str(getattr(result, "detail", "") or "")
            return self._failure(
                request,
                metadata,
                started,
                f"{error_code}:{detail}" if detail else error_code,
            )

        transition_output_dispatch_lifecycle(
            metadata,
            DISPATCH_PHASE_ISSUED,
            transport_id=str(metadata.get("output_transport_id", self.name) or self.name),
            action=request.action,
            detail=(
                f"external capability invocation completed provider={target['provider_id']} "
                f"capability={target['capability_id']}"
            ),
        )
        metadata["input_applied_at_monotonic"] = time.monotonic()
        metadata["input_applied_anchor_contract"] = "external_integration_invoke_return_v0_1"
        dispatch_meta["invoked"] = True
        dispatch_meta["succeeded"] = True
        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode="external_capability",
            coordinate_space="external_capability",
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            cursor_seized=False,
            background=True,
            dry_run=False,
            warnings=[
                "External-native OutputTransport invoked one exact host-admitted capability; no OS/HID fallback is available."
            ],
            fallback_chain=["external_native_capability exact invocation succeeded"],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            metadata=metadata,
        )

    def _failure(
        self,
        request: InputRequest,
        metadata: dict[str, Any],
        started: float,
        error: str,
        *,
        fallback_chain: list[str] | None = None,
    ) -> InputResult:
        dispatch = metadata.get("external_native_capability")
        if isinstance(dispatch, dict):
            dispatch["succeeded"] = False
            dispatch["error"] = str(error or "")
        return InputResult(
            ok=False,
            action=request.action,
            backend=self.name,
            target_mode="external_capability",
            coordinate_space="external_capability",
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            cursor_seized=False,
            background=True,
            dry_run=False,
            warnings=[],
            error=str(error or "EXTERNAL_NATIVE_INVOCATION_FAILED"),
            fallback_chain=fallback_chain or ["external_native_capability failed closed; no fallback"],
            timestamp=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            metadata=metadata,
        )


__all__ = [
    "EXTERNAL_NATIVE_CAPABILITY_BACKEND",
    "EXTERNAL_NATIVE_INVOKE_ACTION",
    "EXTERNAL_NATIVE_DISPATCH_SCHEMA",
    "EXTERNAL_NATIVE_DISPATCH_CONTRACT",
    "ExternalNativeOutputError",
    "ExternalNativeCapabilityInputBackend",
]
