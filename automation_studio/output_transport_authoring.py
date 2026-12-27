from __future__ import annotations

"""Product authoring projection for explicit OutputTransport resources.

P0/OP1 keeps execution authority exactly where DA0->DA4 sealed it:
Saved Blueprint v2 -> RuntimePlan -> unique Runner -> DesktopActuationProduct ->
InputService.  This module is deliberately read-only with respect to execution.
It exposes host-owned backend facts and host-admitted external capability policy
so the normal resource editor can author explicit OutputTransport resources
without asking users to hand-write backend-specific JSON.

External discovery is optional enrichment only.  Provider-advertised metadata
never grants authority; the exact host-owned capability policy remains truth.
"""

from copy import deepcopy
from dataclasses import asdict, dataclass, field
import uuid
from typing import Any, Mapping

from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    create_default_bounded_external_integration_host,
)
from automation_studio.io_transport_resources import OutputTransportResource
from automation_studio.services.input_service import InputService


OUTPUT_TRANSPORT_AUTHORING_SCHEMA = "output_transport_authoring_catalog_v0_1"
OUTPUT_TRANSPORT_READINESS_SCHEMA = "output_transport_readiness_projection_v0_1"
OUTPUT_TRANSPORT_READINESS_CONTRACT = (
    "read_only_current_host_outputtransport_resource_preflight_diagnostics_projection_"
    "no_dispatch_no_runtime_admission_no_auto_backend_no_fallback_v0_1"
)
OUTPUT_TRANSPORT_AUTHORING_CONTRACT = (
    "explicit_backend_aware_outputtransport_authoring_host_catalog_external_policy_"
    "discovery_metadata_only_no_auto_backend_no_fallback_no_execution_authority_v0_1"
)

@dataclass(frozen=True)
class OutputTransportBackendAuthoringDescriptor:
    """Read-only authoring projection of one canonical input-backend descriptor."""

    backend_id: str
    label: str
    description: str
    supported_actions: tuple[str, ...]
    capabilities: tuple[str, ...]
    managed_settings: tuple[str, ...]
    default_settings: dict[str, Any]
    dry_run: bool
    background: bool
    cursor_seized: bool
    requires_admin: bool
    supports_mouse: bool
    supports_keyboard: bool
    supports_drag: bool
    supports_scroll: bool
    supports_text: bool
    supports_hotkey: bool
    supports_window_handle: bool
    requires_foreground: bool
    foreground_policy: str
    requires_foreground_activation: bool
    risk_level: str
    actuation_authority_class: str
    actuation_ownership_domain: str
    actuation_target_scope: str

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["supported_actions"] = list(self.supported_actions)
        payload["capabilities"] = list(self.capabilities)
        payload["managed_settings"] = list(self.managed_settings)
        payload["default_settings"] = deepcopy(self.default_settings)
        return payload


@dataclass(frozen=True)
class ExternalCapabilityAuthoringDescriptor:
    provider_id: str
    adapter_id: str
    endpoint_identity: str
    capability_id: str
    external_name: str
    side_effect_class: str
    allow_invoke: bool
    discovered: bool = False
    display_name: str = ""
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    annotations: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["input_schema"] = deepcopy(self.input_schema)
        payload["output_schema"] = deepcopy(self.output_schema)
        payload["annotations"] = deepcopy(self.annotations)
        payload["host_policy_truth"] = True
        payload["provider_metadata_grants_authority"] = False
        return payload


@dataclass(frozen=True)
class OutputTransportReadinessDiagnostic:
    code: str
    level: str
    message: str
    path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OutputTransportReadinessProjection:
    status: str
    backend_id: str
    transport_id: str
    resource_ready: bool
    host_backend_registered: bool
    host_settings_preflight_ready: bool
    runtime_context_required: bool
    runtime_requirements: tuple[str, ...] = field(default_factory=tuple)
    settings_preflight: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[OutputTransportReadinessDiagnostic, ...] = field(default_factory=tuple)
    preflight_only: bool = True
    execution_enabled: bool = False
    dispatcher_called: bool = False
    dispatch_ready: bool = False
    schema: str = OUTPUT_TRANSPORT_READINESS_SCHEMA
    contract: str = OUTPUT_TRANSPORT_READINESS_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "status": self.status,
            "backend_id": self.backend_id,
            "transport_id": self.transport_id,
            "resource_ready": self.resource_ready,
            "host_backend_registered": self.host_backend_registered,
            "host_settings_preflight_ready": self.host_settings_preflight_ready,
            "runtime_context_required": self.runtime_context_required,
            "runtime_requirements": list(self.runtime_requirements),
            "settings_preflight": deepcopy(self.settings_preflight),
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "preflight_only": self.preflight_only,
            "execution_enabled": self.execution_enabled,
            "dispatcher_called": self.dispatcher_called,
            "dispatch_ready": self.dispatch_ready,
            "boundaries": {
                "read_only_projection": True,
                "current_host_fact_only": True,
                "resource_validation_authority": False,
                "runtime_admission_authority": False,
                "automatic_backend_selection": False,
                "silent_fallback": False,
                "provider_discovery_performed": False,
                "external_invocation_performed": False,
            },
        }


class OutputTransportAuthoringCatalog:
    """Read-only authoring catalog for the normal product resource editor.

    The object may perform explicit provider discovery when the editor/user asks
    for it, but it never dispatches an action and never chooses a backend or
    external capability on the user's behalf.
    """

    def __init__(
        self,
        *,
        input_service: InputService | None = None,
        external_integration_host: BoundedExternalIntegrationHost | None = None,
    ) -> None:
        if input_service is not None and external_integration_host is None:
            raise ValueError(
                "external_integration_host is required when injecting InputService so authoring policy and backend preflight share one host truth"
            )
        host = external_integration_host or create_default_bounded_external_integration_host()
        self.external_integration_host = host
        self.input_service = input_service or InputService(external_integration_host=host)

        descriptors: dict[str, OutputTransportBackendAuthoringDescriptor] = {}
        for raw_spec in self.input_service.available_backends():
            spec = dict(raw_spec)
            backend_id = str(spec.get("backend_id", "") or "").strip()
            if not backend_id:
                continue
            descriptors[backend_id] = OutputTransportBackendAuthoringDescriptor(
                backend_id=backend_id,
                label=str(spec.get("label", backend_id) or backend_id),
                description=str(spec.get("description", "") or ""),
                supported_actions=tuple(
                    str(item) for item in spec.get("supported_actions", []) or [] if str(item)
                ),
                capabilities=tuple(
                    str(item) for item in spec.get("capabilities", []) or [] if str(item)
                ),
                managed_settings=tuple(
                    str(item)
                    for item in spec.get("managed_transport_settings", []) or []
                    if str(item)
                ),
                default_settings=deepcopy(
                    dict(spec.get("default_transport_settings", {}) or {})
                ),
                dry_run=bool(spec.get("dry_run", True)),
                background=bool(spec.get("background", False)),
                cursor_seized=bool(spec.get("cursor_seized", False)),
                requires_admin=bool(spec.get("requires_admin", False)),
                supports_mouse=bool(spec.get("supports_mouse", False)),
                supports_keyboard=bool(spec.get("supports_keyboard", False)),
                supports_drag=bool(spec.get("supports_drag", False)),
                supports_scroll=bool(spec.get("supports_scroll", False)),
                supports_text=bool(spec.get("supports_text", False)),
                supports_hotkey=bool(spec.get("supports_hotkey", False)),
                supports_window_handle=bool(spec.get("supports_window_handle", False)),
                requires_foreground=bool(spec.get("requires_foreground", False)),
                foreground_policy=str(spec.get("foreground_policy", "none") or "none"),
                requires_foreground_activation=bool(
                    spec.get("requires_foreground_activation", False)
                ),
                risk_level=str(spec.get("risk_level", "unknown") or "unknown"),
                actuation_authority_class=str(
                    spec.get("actuation_authority_class", "") or ""
                ),
                actuation_ownership_domain=str(
                    spec.get("actuation_ownership_domain", "") or ""
                ),
                actuation_target_scope=str(
                    spec.get("actuation_target_scope", "") or ""
                ),
            )
        self._backends = descriptors
        self._discovery_cache: dict[str, dict[str, ExternalCapabilityAuthoringDescriptor]] = {}
        self._last_discovery: dict[str, dict[str, Any]] = {}

    def backend_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._backends))

    def backend(self, backend_id: str) -> OutputTransportBackendAuthoringDescriptor | None:
        return self._backends.get(str(backend_id or "").strip())

    def managed_settings_for_backend(self, backend_id: str) -> tuple[str, ...]:
        descriptor = self.backend(backend_id)
        return descriptor.managed_settings if descriptor else ()

    def external_policy_catalog(self) -> tuple[dict[str, Any], ...]:
        snapshot = self.external_integration_host.provider_policy_catalog()
        providers = snapshot.get("providers", []) if isinstance(snapshot, Mapping) else []
        return tuple(deepcopy(dict(item)) for item in providers if isinstance(item, Mapping))

    def external_provider_ids(self) -> tuple[str, ...]:
        return tuple(
            str(item.get("provider_id", "") or "")
            for item in self.external_policy_catalog()
            if str(item.get("provider_id", "") or "")
        )

    def external_capabilities(
        self,
        provider_id: str,
        *,
        include_denied: bool = True,
    ) -> tuple[ExternalCapabilityAuthoringDescriptor, ...]:
        provider_id = str(provider_id or "").strip()
        policy_provider = next(
            (item for item in self.external_policy_catalog() if str(item.get("provider_id", "") or "") == provider_id),
            None,
        )
        if policy_provider is None:
            return ()
        discovered = self._discovery_cache.get(provider_id, {})
        result: list[ExternalCapabilityAuthoringDescriptor] = []
        for raw in policy_provider.get("capabilities", []) or []:
            if not isinstance(raw, Mapping):
                continue
            allow_invoke = bool(raw.get("allow_invoke", False))
            if not include_denied and not allow_invoke:
                continue
            capability_id = str(raw.get("capability_id", "") or "")
            enrichment = discovered.get(capability_id)
            if enrichment is not None:
                result.append(enrichment)
                continue
            result.append(
                ExternalCapabilityAuthoringDescriptor(
                    provider_id=provider_id,
                    adapter_id=str(policy_provider.get("adapter_id", "") or ""),
                    endpoint_identity=str(policy_provider.get("endpoint_identity", "") or ""),
                    capability_id=capability_id,
                    external_name=str(raw.get("external_name", "") or ""),
                    side_effect_class=str(raw.get("side_effect_class", "") or ""),
                    allow_invoke=allow_invoke,
                    description=raw.get("description", ""),
                    input_schema=raw.get("input_schema", {}),
                )
            )
        return tuple(result)

    def discover_external_provider(
        self,
        provider_id: str,
        *,
        timeout_ms: int = 5000,
    ) -> dict[str, Any]:
        provider_id = str(provider_id or "").strip()
        if not provider_id:
            return {
                "ok": False,
                "provider_id": "",
                "error_code": "EXTERNAL_AUTHORING_PROVIDER_REQUIRED",
                "detail": "",
                "capabilities": [],
                "discovery_is_authority": False,
            }
        request_id = f"authoring.discover.{uuid.uuid4().hex}"
        result = self.external_integration_host.discover(
            provider_id,
            request_id=request_id,
            timeout_ms=int(timeout_ms),
        )
        payload = result.to_dict()
        descriptor_by_name = {item.external_name: item for item in result.capabilities}
        availability_by_capability = {item.capability_id: item for item in result.availability}
        enriched: dict[str, ExternalCapabilityAuthoringDescriptor] = {}
        for policy_item in self.external_capabilities(provider_id):
            availability = availability_by_capability.get(policy_item.capability_id)
            descriptor = descriptor_by_name.get(policy_item.external_name)
            # Provider metadata enriches only an already host-policy-admitted identity.
            # Unadvertised/rejected external names never become selectable authority.
            enriched[policy_item.capability_id] = ExternalCapabilityAuthoringDescriptor(
                provider_id=policy_item.provider_id,
                adapter_id=policy_item.adapter_id,
                endpoint_identity=policy_item.endpoint_identity,
                capability_id=policy_item.capability_id,
                external_name=policy_item.external_name,
                side_effect_class=policy_item.side_effect_class,
                allow_invoke=(
                    bool(availability.invoke_allowed)
                    if availability is not None
                    else policy_item.allow_invoke
                ),
                discovered=descriptor is not None,
                display_name="" if descriptor is None else descriptor.display_name,
                description="" if descriptor is None else descriptor.description,
                input_schema={} if descriptor is None else deepcopy(descriptor.input_schema),
                output_schema={} if descriptor is None else deepcopy(descriptor.output_schema),
                annotations={} if descriptor is None else deepcopy(descriptor.annotations),
            )
        self._discovery_cache[provider_id] = enriched
        snapshot = {
            "ok": bool(result.ok),
            "provider_id": provider_id,
            "adapter_id": result.identity.adapter_id,
            "request_id": result.request_id,
            "error_code": result.error_code,
            "detail": result.detail,
            "capabilities": [item.to_dict() for item in self.external_capabilities(provider_id)],
            "rejected_external_names": list(result.rejected_external_names),
            "protocol_metadata": deepcopy(result.protocol_metadata),
            "discovery_is_authority": False,
            "host_policy_remains_authority": True,
        }
        self._last_discovery[provider_id] = deepcopy(snapshot)
        return snapshot

    def preflight_transport_value(self, value: Mapping[str, Any]) -> OutputTransportReadinessProjection:
        """Project current-host readiness facts for one OutputTransport draft.

        This is deliberately weaker than runtime dispatch admission.  It may
        validate the selected host backend and backend-specific settings, but it
        never obtains live-input authority, resolves a WindowTarget, acquires
        ownership, performs provider discovery, or dispatches any output.
        """

        payload = dict(value or {}) if isinstance(value, Mapping) else {}
        transport_id = str(payload.get("transport_id", "") or "").strip()
        backend_id = str(payload.get("backend_id", "") or "").strip()
        diagnostics: list[OutputTransportReadinessDiagnostic] = []
        settings_preflight: dict[str, Any] = {}
        descriptor = self.backend(backend_id)

        # Reuse the portable formal-resource validator first.  Current-machine
        # Host availability is intentionally a separate projection so a missing
        # local plugin/provider never becomes Saved Blueprint schema truth.
        try:
            from automation_studio.formal_resource_authoring import validate_formal_resource_candidate
            from automation_studio.io_transport_resources import OUTPUT_TRANSPORT_RESOURCE_TYPE

            for issue in validate_formal_resource_candidate(
                OUTPUT_TRANSPORT_RESOURCE_TYPE,
                transport_id or "output_transport.readiness.draft",
                payload,
                [],
            ):
                diagnostics.append(OutputTransportReadinessDiagnostic(
                    code=str(issue.code or "OUTPUT_TRANSPORT_RESOURCE_INVALID"),
                    level="error",
                    path=str(issue.path or ""),
                    message=str(issue.message or ""),
                ))
        except Exception as exc:
            diagnostics.append(OutputTransportReadinessDiagnostic(
                code="OUTPUT_TRANSPORT_FORMAL_VALIDATION_FAILED",
                level="error",
                path="",
                message=f"{type(exc).__name__}: {exc}",
            ))

        if descriptor is None:
            diagnostics.append(OutputTransportReadinessDiagnostic(
                code="OUTPUT_BACKEND_NOT_REGISTERED",
                level="error",
                path="backend_id",
                message=f"当前 Host 未注册输出后端：{backend_id or '<empty>'}",
            ))
        settings_raw = payload.get("settings", {})
        settings = dict(settings_raw) if isinstance(settings_raw, Mapping) else {}
        if not isinstance(settings_raw, Mapping):
            diagnostics.append(OutputTransportReadinessDiagnostic(
                code="OUTPUT_TRANSPORT_SETTINGS_NOT_OBJECT",
                level="error",
                path="settings",
                message="OutputTransport settings 必须是对象。",
            ))

        if not any(item.level == "error" for item in diagnostics):
            try:
                OutputTransportResource(
                    transport_id=transport_id,
                    backend_id=backend_id,
                    enabled=bool(payload.get("enabled", True)),
                    fallback_policy=str(payload.get("fallback_policy", "none") or "none"),
                    settings=settings,
                    resource_revision=str(payload.get("resource_revision", "rev-0001") or "rev-0001"),
                ).validate()
            except Exception as exc:
                diagnostics.append(OutputTransportReadinessDiagnostic(
                    code="OUTPUT_TRANSPORT_RESOURCE_INVALID",
                    level="error",
                    path="",
                    message=str(exc),
                ))

        if descriptor is not None and not any(item.level == "error" for item in diagnostics):
            try:
                settings_preflight = self.input_service.preflight_backend_transport_settings(
                    backend_id,
                    settings,
                )
            except Exception as exc:
                raw = str(exc) or type(exc).__name__
                code = raw.split(":", 1)[0].strip() or type(exc).__name__
                diagnostics.append(OutputTransportReadinessDiagnostic(
                    code=code,
                    level="error",
                    path="settings",
                    message=raw,
                ))

        runtime_requirements: list[str] = []
        if descriptor is not None and not descriptor.dry_run:
            runtime_requirements.extend((
                "trusted_live_output_authority",
                f"ownership:{descriptor.actuation_ownership_domain or 'unspecified'}",
                "output_dispatch_final_admission",
            ))
            if (
                descriptor.actuation_target_scope == "exact_window"
                or descriptor.actuation_authority_class == "targeted_os"
            ):
                runtime_requirements.append("fresh_exact_window_target")
            if descriptor.requires_foreground:
                runtime_requirements.append("foreground_target_condition")
            if descriptor.actuation_authority_class == "external_native":
                runtime_requirements.extend((
                    "host_policy_exact_provider_capability",
                    "process_isolated_external_integration_host",
                ))

        has_error = any(item.level == "error" for item in diagnostics)
        if has_error:
            status = "blocked"
        elif descriptor is not None and descriptor.dry_run:
            status = "ready_no_real_output"
        else:
            status = "resource_ready_runtime_context_required"

        return OutputTransportReadinessProjection(
            status=status,
            backend_id=backend_id,
            transport_id=transport_id,
            resource_ready=not has_error,
            host_backend_registered=descriptor is not None,
            host_settings_preflight_ready=descriptor is not None and not has_error,
            runtime_context_required=bool(descriptor is not None and not descriptor.dry_run and not has_error),
            runtime_requirements=tuple(dict.fromkeys(runtime_requirements)),
            settings_preflight=deepcopy(settings_preflight),
            diagnostics=tuple(diagnostics),
        )

    def last_discovery(self, provider_id: str) -> dict[str, Any]:
        return deepcopy(self._last_discovery.get(str(provider_id or "").strip(), {}))

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": OUTPUT_TRANSPORT_AUTHORING_SCHEMA,
            "contract": OUTPUT_TRANSPORT_AUTHORING_CONTRACT,
            "backends": [self._backends[key].to_dict() for key in sorted(self._backends)],
            "external_policy_catalog": [deepcopy(item) for item in self.external_policy_catalog()],
            "boundaries": {
                "explicit_backend_selection_required": True,
                "automatic_backend_selection": False,
                "silent_fallback": False,
                "dispatch_authority": False,
                "runner_authority": False,
                "runtime_plan_authority": False,
                "provider_discovery_grants_authority": False,
                "host_capability_policy_remains_authority": True,
                "mcp_core_dependency": False,
            },
        }


__all__ = [
    "ExternalCapabilityAuthoringDescriptor",
    "OUTPUT_TRANSPORT_AUTHORING_CONTRACT",
    "OUTPUT_TRANSPORT_AUTHORING_SCHEMA",
    "OUTPUT_TRANSPORT_READINESS_CONTRACT",
    "OUTPUT_TRANSPORT_READINESS_SCHEMA",
    "OutputTransportAuthoringCatalog",
    "OutputTransportBackendAuthoringDescriptor",
    "OutputTransportReadinessDiagnostic",
    "OutputTransportReadinessProjection",
]
