from __future__ import annotations

"""Backend-neutral terminal diagnostics for explicit OutputTransport execution.

OP3 does not add an execution path.  It projects facts that already exist after
one canonical product run: DesktopActuationProduct bindings, InputService
OutputDispatchLifecycle metadata, run-scoped ownership cleanup and (for
external-native output) the exact host-admitted provider/capability identity.

The projection intentionally excludes external arguments/content and never
performs discovery, invocation, dispatch, admission or backend selection.
"""

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping


OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTICS_SCHEMA = "output_transport_execution_diagnostics_v0_1"
OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTICS_CONTRACT = (
    "canonical_terminal_outputtransport_execution_facts_projection_"
    "backend_neutral_no_dispatch_no_authority_no_auto_backend_no_fallback_v0_1"
)
OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTIC_KEY = "output_transport_execution"
_MAX_DISPATCH_ROWS = 32


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _sequence(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _text(value: Any) -> str:
    return str(value or "")


@dataclass(frozen=True)
class OutputTransportExecutionDispatch:
    source_family: str
    action: str
    backend_id: str
    transport_id: str
    ok: bool
    phase: str
    issued: bool
    terminal: bool
    authority_class: str = ""
    ownership_domain: str = ""
    target_scope: str = ""
    background: bool | None = None
    cursor_seized: bool | None = None
    error: str = ""
    fallback_chain: tuple[str, ...] = field(default_factory=tuple)
    external_provider_id: str = ""
    external_capability_id: str = ""
    external_adapter_id: str = ""
    external_succeeded: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["fallback_chain"] = list(self.fallback_chain)
        return payload


@dataclass(frozen=True)
class OutputTransportExecutionProjection:
    run_id: str
    status: str
    transport_bindings: tuple[dict[str, Any], ...]
    dispatches: tuple[OutputTransportExecutionDispatch, ...]
    dispatch_count: int
    success_count: int
    failure_count: int
    cancelled_before_issue_count: int
    issued_count: int
    ownership_clean: bool
    terminal_input_release_confirmed: bool
    unique_runner: bool
    second_runner: bool
    automatic_backend_selection: bool
    silent_fallback: bool
    truncated_dispatch_count: int = 0
    schema: str = OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTICS_SCHEMA
    contract: str = OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTICS_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "run_id": self.run_id,
            "status": self.status,
            "transport_bindings": [deepcopy(dict(item)) for item in self.transport_bindings],
            "dispatches": [item.to_dict() for item in self.dispatches],
            "dispatch_count": self.dispatch_count,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "cancelled_before_issue_count": self.cancelled_before_issue_count,
            "issued_count": self.issued_count,
            "ownership_clean": self.ownership_clean,
            "terminal_input_release_confirmed": self.terminal_input_release_confirmed,
            "unique_runner": self.unique_runner,
            "second_runner": self.second_runner,
            "automatic_backend_selection": self.automatic_backend_selection,
            "silent_fallback": self.silent_fallback,
            "truncated_dispatch_count": self.truncated_dispatch_count,
            "boundaries": {
                "projection_only": True,
                "execution_authority": False,
                "runtime_admission_authority": False,
                "backend_selection_authority": False,
                "provider_discovery_performed": False,
                "external_invocation_performed_by_projection": False,
                "external_arguments_or_content_projected": False,
                "mcp_core_dependency": False,
            },
        }


def _family_bindings(diagnostics: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    actuation = _mapping(diagnostics.get("desktop_actuation_product"))
    result: list[dict[str, Any]] = []
    for raw in _sequence(actuation.get("families")):
        item = _mapping(raw)
        provider = _mapping(item.get("provider"))
        result.append(
            {
                "family": _text(item.get("family")),
                "executor_surface": _text(item.get("executor_surface")),
                "backend_id": _text(item.get("backend_id")),
                "output_transport_id": _text(item.get("output_transport_id")),
                "policy_resource_id": _text(item.get("policy_resource_id")),
                "real_input": bool(item.get("real_input", False)),
                "authority_class": _text(provider.get("authority_class")),
                "ownership_domain": _text(provider.get("ownership_domain")),
                "target_scope": _text(provider.get("target_scope")),
                "background": bool(provider.get("background", False)),
                "cursor_seized": bool(provider.get("cursor_seized", False)),
                "requires_foreground": bool(provider.get("requires_foreground", False)),
            }
        )
    return tuple(result)


def _binding_for_backend(
    bindings: tuple[dict[str, Any], ...],
    backend_id: str,
    transport_id: str,
) -> dict[str, Any]:
    if transport_id:
        for item in bindings:
            if _text(item.get("output_transport_id")) == transport_id:
                return item
    for item in bindings:
        if _text(item.get("backend_id")) == backend_id:
            return item
    return {}


def _dispatch_from_receipt(
    raw_receipt: Any,
    *,
    source_family: str,
    bindings: tuple[dict[str, Any], ...],
) -> OutputTransportExecutionDispatch | None:
    receipt = _mapping(raw_receipt)
    input_result = _mapping(receipt.get("input_result"))
    if not input_result:
        return None
    metadata = _mapping(input_result.get("metadata"))
    lifecycle = _mapping(metadata.get("output_dispatch_lifecycle"))
    backend_id = _text(input_result.get("backend"))
    transport_id = _text(lifecycle.get("transport_id")) or _text(metadata.get("output_transport_id"))
    binding = _binding_for_backend(bindings, backend_id, transport_id)
    external = _mapping(metadata.get("external_native_capability"))
    phase = _text(lifecycle.get("phase"))
    issued = lifecycle.get("issued_at_monotonic") is not None
    fallback_raw = input_result.get("fallback_chain")
    fallback_chain = tuple(_text(item) for item in _sequence(fallback_raw) if _text(item))
    external_succeeded: bool | None = None
    if external:
        external_succeeded = bool(external.get("succeeded", False))
    return OutputTransportExecutionDispatch(
        source_family=source_family,
        action=_text(receipt.get("action")) or _text(input_result.get("action")) or _text(lifecycle.get("action")),
        backend_id=backend_id,
        transport_id=transport_id,
        ok=bool(receipt.get("ok", input_result.get("ok", False))),
        phase=phase,
        issued=issued,
        terminal=bool(lifecycle.get("terminal", False)),
        authority_class=_text(binding.get("authority_class")),
        ownership_domain=_text(binding.get("ownership_domain")),
        target_scope=_text(binding.get("target_scope")),
        background=(bool(input_result.get("background")) if "background" in input_result else None),
        cursor_seized=(bool(input_result.get("cursor_seized")) if "cursor_seized" in input_result else None),
        error=_text(input_result.get("error")) or ("" if bool(receipt.get("ok", False)) else _text(receipt.get("reason"))),
        fallback_chain=fallback_chain,
        external_provider_id=_text(external.get("provider_id")),
        external_capability_id=_text(external.get("capability_id")),
        external_adapter_id=_text(external.get("adapter_id")),
        external_succeeded=external_succeeded,
    )


def _receipt_sources(diagnostics: Mapping[str, Any]) -> list[tuple[str, Any]]:
    result: list[tuple[str, Any]] = []

    supervised = _mapping(diagnostics.get("supervised_desktop_io"))
    for receipt in _sequence(supervised.get("receipts")):
        result.append(("supervised_desktop", receipt))

    atomic = _mapping(diagnostics.get("atomic_input_product"))
    last_atomic = _mapping(atomic.get("last_receipt"))
    if last_atomic:
        result.append(("atomic_compatibility", last_atomic))

    generic = _mapping(diagnostics.get("generic_input_product"))
    external_bounded = _mapping(generic.get("external_bounded_input"))
    last_generic = _mapping(external_bounded.get("last_receipt"))
    if last_generic:
        result.append(("generic_semantic", last_generic))

    return result


def project_output_transport_execution(
    service_diagnostics: Mapping[str, Any] | None,
    *,
    run_id: str = "",
) -> OutputTransportExecutionProjection:
    diagnostics = _mapping(service_diagnostics)
    bindings = _family_bindings(diagnostics)

    dispatches_all: list[OutputTransportExecutionDispatch] = []
    for source_family, receipt in _receipt_sources(diagnostics):
        row = _dispatch_from_receipt(receipt, source_family=source_family, bindings=bindings)
        if row is not None:
            dispatches_all.append(row)

    dispatch_count = len(dispatches_all)
    success_count = sum(1 for item in dispatches_all if item.ok)
    cancelled_before_issue_count = sum(
        1 for item in dispatches_all if item.phase == "CANCELLED_BEFORE_ISSUE"
    )
    failure_count = dispatch_count - success_count
    issued_count = sum(1 for item in dispatches_all if item.issued)

    actuation = _mapping(diagnostics.get("desktop_actuation_product"))
    cleanup = _mapping(diagnostics.get("canonical_terminal_cleanup"))
    if not cleanup:
        # Historical/current key is intentionally discovered by semantic fields,
        # not by importing a producer and creating a dependency cycle.
        for value in diagnostics.values():
            candidate = _mapping(value)
            if (
                candidate.get("schema") == "canonical_terminal_cleanup_receipt_v0_1"
                and "terminal_input_release_confirmed" in candidate
            ):
                cleanup = candidate
                break

    physical_clean = bool(actuation.get("physical_hid_ownership_clean", True))
    exact_window_clean = bool(actuation.get("exact_window_ownership_clean", True))
    external_clean = bool(actuation.get("external_capability_ownership_clean", True))
    ownership_clean = physical_clean and exact_window_clean and external_clean
    terminal_release_confirmed = bool(cleanup.get("terminal_input_release_confirmed", ownership_clean))

    if dispatch_count == 0:
        status = "no_dispatch_observed"
    elif failure_count == 0 and terminal_release_confirmed and ownership_clean:
        status = "completed_clean"
    elif cancelled_before_issue_count == dispatch_count and issued_count == 0:
        status = "cancelled_before_issue"
    else:
        status = "completed_with_failure"

    truncated = max(0, dispatch_count - _MAX_DISPATCH_ROWS)
    dispatches = tuple(dispatches_all[-_MAX_DISPATCH_ROWS:])

    return OutputTransportExecutionProjection(
        run_id=str(run_id or ""),
        status=status,
        transport_bindings=bindings,
        dispatches=dispatches,
        dispatch_count=dispatch_count,
        success_count=success_count,
        failure_count=failure_count,
        cancelled_before_issue_count=cancelled_before_issue_count,
        issued_count=issued_count,
        ownership_clean=ownership_clean,
        terminal_input_release_confirmed=terminal_release_confirmed,
        unique_runner=bool(actuation.get("single_runner_execution_truth", True)),
        second_runner=bool(actuation.get("second_runner", False)),
        automatic_backend_selection=bool(actuation.get("automatic_backend_selection", False)),
        silent_fallback=bool(actuation.get("silent_fallback", False)),
        truncated_dispatch_count=truncated,
    )


__all__ = [
    "OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTIC_KEY",
    "OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTICS_CONTRACT",
    "OUTPUT_TRANSPORT_EXECUTION_DIAGNOSTICS_SCHEMA",
    "OutputTransportExecutionDispatch",
    "OutputTransportExecutionProjection",
    "project_output_transport_execution",
]
