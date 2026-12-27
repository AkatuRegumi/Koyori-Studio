from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource

CAPTURE_TRANSPORT_RESOURCE_TYPE = "capture_transport"
OUTPUT_TRANSPORT_RESOURCE_TYPE = "output_transport"
CAPTURE_TRANSPORT_SCHEMA = "capture_transport_resource_v0_1"
OUTPUT_TRANSPORT_SCHEMA = "output_transport_resource_v0_1"
IO_TRANSPORT_FOUNDATION_CONTRACT = "saved_blueprint_explicit_capture_and_output_transport_resources_v0_1"

CAPTURE_TRANSPORT_NOT_FOUND = "CAPTURE_TRANSPORT_NOT_FOUND"
OUTPUT_TRANSPORT_NOT_FOUND = "OUTPUT_TRANSPORT_NOT_FOUND"
TRANSPORT_SCHEMA_INVALID = "TRANSPORT_SCHEMA_INVALID"
TRANSPORT_BINDING_AMBIGUOUS = "TRANSPORT_BINDING_AMBIGUOUS"
TRANSPORT_RESOURCE_NODE_INVALID = "TRANSPORT_RESOURCE_NODE_INVALID"
TRANSPORT_RESOURCE_TYPE_MISMATCH = "TRANSPORT_RESOURCE_TYPE_MISMATCH"
TRANSPORT_PROVIDER_UNAVAILABLE = "TRANSPORT_PROVIDER_UNAVAILABLE"
TRANSPORT_CAPABILITY_MISMATCH = "TRANSPORT_CAPABILITY_MISMATCH"
TRANSPORT_COORDINATE_SPACE_MISMATCH = "TRANSPORT_COORDINATE_SPACE_MISMATCH"
TRANSPORT_SOURCE_KIND_MISMATCH = "TRANSPORT_SOURCE_KIND_MISMATCH"
TRANSPORT_LEGACY_AUTHORITY_CONFLICT = "TRANSPORT_LEGACY_AUTHORITY_CONFLICT"
TRANSPORT_SILENT_FALLBACK_FORBIDDEN = "TRANSPORT_SILENT_FALLBACK_FORBIDDEN"


OUTPUT_TRANSPORT_FOREGROUND_ACTIVATION_MODES = frozenset({"if_needed", "always"})
OUTPUT_TRANSPORT_MAX_TIMING_MS = 1000.0


def _validate_output_transport_settings(settings: Mapping[str, Any]) -> None:
    mode = settings.get("foreground_activation_mode")
    if mode is not None and str(mode or "").strip().lower() not in OUTPUT_TRANSPORT_FOREGROUND_ACTIVATION_MODES:
        raise IOTransportContractError(
            TRANSPORT_SCHEMA_INVALID,
            "OutputTransport foreground_activation_mode must be 'if_needed' or 'always'",
        )
    for key in (
        "foreground_settle_ms",
        "post_action_pause_ms",
        "mouse_click_hold_ms",
        "message_timeout_ms",
    ):
        if key not in settings:
            continue
        value = settings.get(key)
        if isinstance(value, bool):
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, f"OutputTransport {key} must be numeric milliseconds")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, f"OutputTransport {key} must be numeric milliseconds") from exc
        if not math.isfinite(number) or number < 0.0 or number > OUTPUT_TRANSPORT_MAX_TIMING_MS:
            raise IOTransportContractError(
                TRANSPORT_SCHEMA_INVALID,
                f"OutputTransport {key} must be between 0 and {int(OUTPUT_TRANSPORT_MAX_TIMING_MS)} ms",
            )


class IOTransportContractError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


def _mapping(value: Any, *, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, f"{field_name} must be an object")
    return {str(key): item for key, item in value.items()}


@dataclass(frozen=True)
class CaptureTransportResource:
    transport_id: str
    provider_id: str
    enabled: bool = True
    allow_real_capture: bool = True
    fallback_policy: str = "none"
    settings: dict[str, Any] = field(default_factory=dict)
    resource_revision: str = "rev-0001"
    schema: str = CAPTURE_TRANSPORT_SCHEMA
    source_resource_id: str = ""
    binding_source: str = "explicit_resource"

    @classmethod
    def from_blueprint_resource(cls, resource: "BlueprintV2Resource") -> "CaptureTransportResource":
        if str(resource.resource_type or "") != CAPTURE_TRANSPORT_RESOURCE_TYPE:
            raise IOTransportContractError(
                TRANSPORT_RESOURCE_TYPE_MISMATCH,
                f"resource {resource.id!r} is not {CAPTURE_TRANSPORT_RESOURCE_TYPE}",
            )
        data = _mapping(resource.value, field_name=f"resource {resource.id}.value")
        if str(data.get("schema", "") or "") != CAPTURE_TRANSPORT_SCHEMA:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, f"capture transport {resource.id!r} schema invalid")
        transport = cls(
            transport_id=str(data.get("transport_id", resource.id) or resource.id).strip(),
            provider_id=str(data.get("provider_id", "") or "").strip(),
            enabled=bool(data.get("enabled", True)),
            allow_real_capture=bool(data.get("allow_real_capture", True)),
            fallback_policy=str(data.get("fallback_policy", "none") or "none").strip().lower(),
            settings=_mapping(data.get("settings", {}), field_name="capture_transport.settings"),
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            source_resource_id=str(resource.id or ""),
            binding_source="explicit_resource",
        )
        transport.validate()
        return transport

    @classmethod
    def from_compiled_dict(cls, payload: Mapping[str, Any]) -> "CaptureTransportResource":
        data = _mapping(payload, field_name="compiled_capture_transport")
        if str(data.get("schema", "") or "") != CAPTURE_TRANSPORT_SCHEMA:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "compiled CaptureTransport schema invalid")
        transport = cls(
            transport_id=str(data.get("transport_id", "") or "").strip(),
            provider_id=str(data.get("provider_id", "") or "").strip(),
            enabled=bool(data.get("enabled", True)),
            allow_real_capture=bool(data.get("allow_real_capture", True)),
            fallback_policy=str(data.get("fallback_policy", "none") or "none").strip().lower(),
            settings=_mapping(data.get("settings", {}), field_name="compiled_capture_transport.settings"),
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            source_resource_id=str(data.get("source_resource_id", "") or ""),
            binding_source=str(data.get("binding_source", "compiled_resource") or "compiled_resource"),
        )
        transport.validate()
        return transport

    @classmethod
    def from_legacy_capture_backend(cls, payload: Mapping[str, Any]) -> "CaptureTransportResource":
        data = dict(payload or {})
        provider_id = str(data.get("provider_id", "") or "").strip()
        transport = cls(
            transport_id=f"legacy_capture_transport:{provider_id or 'missing'}",
            provider_id=provider_id,
            enabled=bool(data.get("enabled", False)),
            allow_real_capture=bool(data.get("allow_real_capture", False)),
            fallback_policy=("automatic" if bool(data.get("allow_fallback", False)) else "none"),
            settings={
                key: value
                for key, value in data.items()
                if key
                not in {
                    "provider_id",
                    "enabled",
                    "allow_real_capture",
                    "allow_fallback",
                }
            },
            resource_revision="legacy-load-only",
            source_resource_id="",
            binding_source="legacy_capture_backend_migration",
        )
        transport.validate()
        return transport

    def validate(self) -> None:
        if not self.transport_id:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "CaptureTransport transport_id is required")
        if not self.provider_id:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "CaptureTransport provider_id is required")
        if not self.enabled:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "CaptureTransport must be enabled")
        if not self.allow_real_capture:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "CaptureTransport requires allow_real_capture=true")
        if self.fallback_policy != "none":
            raise IOTransportContractError(
                TRANSPORT_SILENT_FALLBACK_FORBIDDEN,
                "CaptureTransport fallback_policy must be 'none'",
            )

    def to_compiled_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": IO_TRANSPORT_FOUNDATION_CONTRACT,
            "transport_id": self.transport_id,
            "provider_id": self.provider_id,
            "enabled": self.enabled,
            "allow_real_capture": self.allow_real_capture,
            "fallback_policy": self.fallback_policy,
            "settings": dict(self.settings),
            "resource_revision": self.resource_revision,
            "source_resource_id": self.source_resource_id,
            "binding_source": self.binding_source,
        }


@dataclass(frozen=True)
class OutputTransportResource:
    transport_id: str
    backend_id: str
    enabled: bool = True
    fallback_policy: str = "none"
    settings: dict[str, Any] = field(default_factory=dict)
    resource_revision: str = "rev-0001"
    schema: str = OUTPUT_TRANSPORT_SCHEMA
    source_resource_id: str = ""
    binding_source: str = "explicit_resource"

    @classmethod
    def from_blueprint_resource(cls, resource: "BlueprintV2Resource") -> "OutputTransportResource":
        if str(resource.resource_type or "") != OUTPUT_TRANSPORT_RESOURCE_TYPE:
            raise IOTransportContractError(
                TRANSPORT_RESOURCE_TYPE_MISMATCH,
                f"resource {resource.id!r} is not {OUTPUT_TRANSPORT_RESOURCE_TYPE}",
            )
        data = _mapping(resource.value, field_name=f"resource {resource.id}.value")
        if str(data.get("schema", "") or "") != OUTPUT_TRANSPORT_SCHEMA:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, f"output transport {resource.id!r} schema invalid")
        transport = cls(
            transport_id=str(data.get("transport_id", resource.id) or resource.id).strip(),
            backend_id=str(data.get("backend_id", "") or "").strip(),
            enabled=bool(data.get("enabled", True)),
            fallback_policy=str(data.get("fallback_policy", "none") or "none").strip().lower(),
            settings=_mapping(data.get("settings", {}), field_name="output_transport.settings"),
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            source_resource_id=str(resource.id or ""),
            binding_source="explicit_resource",
        )
        transport.validate()
        return transport

    @classmethod
    def from_compiled_dict(cls, payload: Mapping[str, Any]) -> "OutputTransportResource":
        data = _mapping(payload, field_name="compiled_output_transport")
        if str(data.get("schema", "") or "") != OUTPUT_TRANSPORT_SCHEMA:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "compiled OutputTransport schema invalid")
        transport = cls(
            transport_id=str(data.get("transport_id", "") or "").strip(),
            backend_id=str(data.get("backend_id", "") or "").strip(),
            enabled=bool(data.get("enabled", True)),
            fallback_policy=str(data.get("fallback_policy", "none") or "none").strip().lower(),
            settings=_mapping(data.get("settings", {}), field_name="compiled_output_transport.settings"),
            resource_revision=str(data.get("resource_revision", "rev-0001") or "rev-0001"),
            source_resource_id=str(data.get("source_resource_id", "") or ""),
            binding_source=str(data.get("binding_source", "compiled_resource") or "compiled_resource"),
        )
        transport.validate()
        return transport

    def validate(self) -> None:
        if not self.transport_id:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "OutputTransport transport_id is required")
        if not self.backend_id:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "OutputTransport backend_id is required")
        if not self.enabled:
            raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, "OutputTransport must be enabled")
        if self.fallback_policy != "none":
            raise IOTransportContractError(
                TRANSPORT_SILENT_FALLBACK_FORBIDDEN,
                "OutputTransport fallback_policy must be 'none'",
            )
        _validate_output_transport_settings(self.settings)

    def to_compiled_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": IO_TRANSPORT_FOUNDATION_CONTRACT,
            "transport_id": self.transport_id,
            "backend_id": self.backend_id,
            "enabled": self.enabled,
            "fallback_policy": self.fallback_policy,
            "settings": dict(self.settings),
            "resource_revision": self.resource_revision,
            "source_resource_id": self.source_resource_id,
            "binding_source": self.binding_source,
        }


@dataclass(frozen=True)
class CaptureProviderDescriptor:
    provider_id: str
    source_kinds: frozenset[str]
    coordinate_spaces: frozenset[str]
    requires_window: bool
    factory: Callable[..., Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "source_kinds": sorted(self.source_kinds),
            "coordinate_spaces": sorted(self.coordinate_spaces),
            "requires_window": self.requires_window,
        }


@dataclass
class CaptureProviderRegistry:
    """Host-owned capture provider registry.

    The registry owns technical provider materialization only.  It never sees
    Blueprint business steps, Controller state or input policy.
    """

    _providers: dict[str, CaptureProviderDescriptor] = field(default_factory=dict)

    def register(self, descriptor: CaptureProviderDescriptor) -> None:
        provider_id = str(descriptor.provider_id or "").strip()
        if not provider_id:
            raise ValueError("capture provider descriptor requires provider_id")
        if provider_id in self._providers:
            raise ValueError(f"duplicate capture provider_id: {provider_id}")
        self._providers[provider_id] = descriptor

    def descriptor(self, provider_id: str) -> CaptureProviderDescriptor:
        descriptor = self._providers.get(str(provider_id or "").strip())
        if descriptor is None:
            raise IOTransportContractError(
                TRANSPORT_PROVIDER_UNAVAILABLE,
                f"capture provider {provider_id!r} is not registered by the product host",
            )
        return descriptor

    def preflight(self, transport: CaptureTransportResource, *, source_kind: str, coordinate_space: str) -> CaptureProviderDescriptor:
        descriptor = self.descriptor(transport.provider_id)
        if str(source_kind or "") not in descriptor.source_kinds:
            raise IOTransportContractError(
                TRANSPORT_SOURCE_KIND_MISMATCH,
                f"capture provider {transport.provider_id!r} does not support source_kind {source_kind!r}",
            )
        if str(coordinate_space or "") not in descriptor.coordinate_spaces:
            raise IOTransportContractError(
                TRANSPORT_COORDINATE_SPACE_MISMATCH,
                f"capture provider {transport.provider_id!r} does not support coordinate_space {coordinate_space!r}",
            )
        return descriptor

    def create(
        self,
        transport: CaptureTransportResource,
        *,
        perception: Any,
        binding: Any,
        source_kind: str,
        coordinate_space: str,
        window_service: Any | None = None,
        windows_capture_module: Any | None = None,
        mss_provider: Any | None = None,
        project_root: Path | None = None,
    ) -> Any:
        descriptor = self.preflight(
            transport,
            source_kind=source_kind,
            coordinate_space=coordinate_space,
        )
        return descriptor.factory(
            perception=perception,
            binding=binding,
            transport=transport,
            window_service=window_service,
            windows_capture_module=windows_capture_module,
            mss_provider=mss_provider,
            project_root=project_root,
        )

    def available(self) -> list[dict[str, Any]]:
        return [self._providers[key].to_dict() for key in sorted(self._providers)]

    @classmethod
    def default(
        cls,
        *,
        wgc_provider_factory: Callable[..., Any] | None = None,
        mss_window_provider_factory: Callable[..., Any] | None = None,
        mss_virtual_desktop_provider_factory: Callable[..., Any] | None = None,
        native_wgc_gpu_provider_factory: Callable[..., Any] | None = None,
        native_dxgi_gpu_provider_factory: Callable[..., Any] | None = None,
    ) -> "CaptureProviderRegistry":
        from automation_studio.mss_window_capture import MSS_PROVIDER_ID, create_explicit_mss_provider
        from automation_studio.mss_virtual_desktop_capture import (
            MSS_VIRTUAL_DESKTOP_PROVIDER_ID,
            create_explicit_mss_virtual_desktop_provider,
        )
        from automation_studio.wgc_window_capture import WGC_PROVIDER_ID, create_explicit_wgc_provider
        from automation_studio.native_wgc_gpu_surface import (
            NATIVE_WGC_GPU_PROVIDER_ID,
            create_native_wgc_gpu_surface_provider,
        )
        from automation_studio.native_dxgi_gpu_surface import (
            NATIVE_DXGI_GPU_PROVIDER_ID,
            create_native_dxgi_gpu_surface_provider,
        )

        wgc_factory = wgc_provider_factory or create_explicit_wgc_provider
        mss_window_factory = mss_window_provider_factory or create_explicit_mss_provider
        mss_desktop_factory = mss_virtual_desktop_provider_factory or create_explicit_mss_virtual_desktop_provider
        native_wgc_gpu_factory = native_wgc_gpu_provider_factory or create_native_wgc_gpu_surface_provider
        native_dxgi_gpu_factory = native_dxgi_gpu_provider_factory or create_native_dxgi_gpu_surface_provider
        registry = cls()

        def create_wgc(**kwargs: Any) -> Any:
            perception = kwargs["perception"]
            binding = kwargs["binding"]
            return wgc_factory(
                perception,
                window_title=binding.window_title,
                window_hwnd=binding.window_hwnd,
                window_service=kwargs.get("window_service"),
                windows_capture_module=kwargs.get("windows_capture_module"),
            )

        def create_mss_window(**kwargs: Any) -> Any:
            perception = kwargs["perception"]
            binding = kwargs["binding"]
            return mss_window_factory(
                perception,
                window_title=binding.window_title,
                window_hwnd=binding.window_hwnd,
                window_service=kwargs.get("window_service"),
                mss_provider=kwargs.get("mss_provider"),
            )

        def create_mss_desktop(**kwargs: Any) -> Any:
            return mss_desktop_factory(mss_provider=kwargs.get("mss_provider"))

        def create_native_wgc_gpu(**kwargs: Any) -> Any:
            binding = kwargs["binding"]
            provider = native_wgc_gpu_factory(
                kwargs["perception"],
                transport=kwargs["transport"],
                window_title=binding.window_title,
                window_hwnd=binding.window_hwnd,
                window_service=kwargs.get("window_service"),
            )
            project_root = kwargs.get("project_root")
            if project_root is not None and hasattr(provider, "project_root"):
                try:
                    if getattr(provider, "project_root", None) is None:
                        provider.project_root = Path(project_root)
                except Exception:
                    pass
            return provider

        def create_native_dxgi_gpu(**kwargs: Any) -> Any:
            provider = native_dxgi_gpu_factory(
                kwargs["perception"],
                transport=kwargs["transport"],
            )
            project_root = kwargs.get("project_root")
            if project_root is not None and hasattr(provider, "project_root"):
                try:
                    if getattr(provider, "project_root", None) is None:
                        provider.project_root = Path(project_root)
                except Exception:
                    pass
            return provider

        registry.register(
            CaptureProviderDescriptor(
                provider_id=MSS_PROVIDER_ID,
                source_kinds=frozenset({"window_client"}),
                coordinate_spaces=frozenset({"window_client"}),
                requires_window=True,
                factory=create_mss_window,
            )
        )
        registry.register(
            CaptureProviderDescriptor(
                provider_id=WGC_PROVIDER_ID,
                source_kinds=frozenset({"window_client"}),
                coordinate_spaces=frozenset({"window_client"}),
                requires_window=True,
                factory=create_wgc,
            )
        )
        registry.register(
            CaptureProviderDescriptor(
                provider_id=NATIVE_WGC_GPU_PROVIDER_ID,
                source_kinds=frozenset({"window_client"}),
                coordinate_spaces=frozenset({"window_client"}),
                requires_window=True,
                factory=create_native_wgc_gpu,
            )
        )
        registry.register(
            CaptureProviderDescriptor(
                provider_id=NATIVE_DXGI_GPU_PROVIDER_ID,
                source_kinds=frozenset({"virtual_desktop", "display"}),
                coordinate_spaces=frozenset({"screen"}),
                requires_window=False,
                factory=create_native_dxgi_gpu,
            )
        )
        registry.register(
            CaptureProviderDescriptor(
                provider_id=MSS_VIRTUAL_DESKTOP_PROVIDER_ID,
                source_kinds=frozenset({"virtual_desktop", "display"}),
                coordinate_spaces=frozenset({"screen"}),
                requires_window=False,
                factory=create_mss_desktop,
            )
        )
        return registry


def project_resource_by_id(project: "BlueprintV2Project", resource_id: str) -> "BlueprintV2Resource" | None:
    resource_id = str(resource_id or "").strip()
    return next((item for item in project.resources if str(item.id or "") == resource_id), None)


def bound_project_resource(
    project: "BlueprintV2Project",
    *,
    node_id: str,
    port_name: str,
    expected_resource_type: str,
) -> "BlueprintV2Resource" | None:
    resources = bound_project_resources(
        project, node_id=node_id, port_name=port_name, expected_resource_type=expected_resource_type, limit=1
    )
    return resources[0] if resources else None


def bound_project_resources(
    project: "BlueprintV2Project", *, node_id: str, port_name: str, expected_resource_type: str,
    limit: int | None = None,
) -> list["BlueprintV2Resource"]:
    edges = [
        edge
        for edge in project.edges
        if bool(edge.enabled)
        and edge.kind == "resource"
        and str(edge.dst_node or "") == str(node_id or "")
        and str(edge.dst_port or "") == str(port_name or "")
    ]
    if not edges:
        return []
    if limit is not None and len(edges) > limit:
        raise IOTransportContractError(
            TRANSPORT_BINDING_AMBIGUOUS,
            f"node {node_id!r} port {port_name!r} has {len(edges)} resource edges",
        )
    return [_resolve_project_resource_edge(project, edge, expected_resource_type) for edge in edges]


def _resolve_project_resource_edge(project, edge, expected_resource_type):
    source_node = next((item for item in project.nodes if str(item.id or "") == str(edge.src_node or "")), None)
    if source_node is None:
        raise IOTransportContractError(
            TRANSPORT_RESOURCE_NODE_INVALID,
            f"resource edge {edge.id!r} source node {edge.src_node!r} is missing",
        )
    resource_id = str(source_node.params.get("resource_id", "") or "").strip()
    if not resource_id:
        raise IOTransportContractError(
            TRANSPORT_RESOURCE_NODE_INVALID,
            f"resource node {source_node.id!r} must bind params.resource_id",
        )
    resource = project_resource_by_id(project, resource_id)
    if resource is None:
        raise IOTransportContractError(
            TRANSPORT_RESOURCE_NODE_INVALID,
            f"resource node {source_node.id!r} references missing resource {resource_id!r}",
        )
    if str(resource.resource_type or "") != expected_resource_type:
        raise IOTransportContractError(
            TRANSPORT_RESOURCE_TYPE_MISMATCH,
            f"resource {resource.id!r} type {resource.resource_type!r} does not match {expected_resource_type!r}",
        )
    return resource


def resolve_capture_transport_for_node(
    project: "BlueprintV2Project",
    *,
    node_id: str,
    legacy_capture_backend: Mapping[str, Any] | None,
) -> CaptureTransportResource:
    resource = bound_project_resource(
        project,
        node_id=node_id,
        port_name="capture_transport",
        expected_resource_type=CAPTURE_TRANSPORT_RESOURCE_TYPE,
    )
    explicit = CaptureTransportResource.from_blueprint_resource(resource) if resource is not None else None
    legacy_payload = dict(legacy_capture_backend or {})
    legacy_provider = str(legacy_payload.get("provider_id", "") or "").strip()
    if explicit is not None:
        if legacy_provider and legacy_provider != explicit.provider_id:
            raise IOTransportContractError(
                TRANSPORT_LEGACY_AUTHORITY_CONFLICT,
                f"scene node {node_id!r} explicit CaptureTransport provider {explicit.provider_id!r} conflicts with legacy capture_backend.provider_id {legacy_provider!r}",
            )
        if bool(legacy_payload.get("allow_fallback", False)):
            raise IOTransportContractError(
                TRANSPORT_SILENT_FALLBACK_FORBIDDEN,
                f"scene node {node_id!r} legacy capture_backend requests fallback while explicit CaptureTransport forbids it",
            )
        return explicit
    if not legacy_provider:
        raise IOTransportContractError(
            CAPTURE_TRANSPORT_NOT_FOUND,
            f"scene node {node_id!r} has neither an explicit CaptureTransport resource nor a legacy provider_id",
        )
    return CaptureTransportResource.from_legacy_capture_backend(legacy_payload)


def resolve_output_transport_for_node(
    project: "BlueprintV2Project",
    *,
    node_id: str,
) -> OutputTransportResource:
    """Resolve the one explicit modern output-backend authority for a node."""

    resource = bound_project_resource(
        project,
        node_id=node_id,
        port_name="output_transport",
        expected_resource_type=OUTPUT_TRANSPORT_RESOURCE_TYPE,
    )
    if resource is None:
        raise IOTransportContractError(
            OUTPUT_TRANSPORT_NOT_FOUND,
            f"node {node_id!r} requires one explicit OutputTransport resource",
        )
    return OutputTransportResource.from_blueprint_resource(resource)


def output_backend_spec(input_service: Any, backend_id: str) -> dict[str, Any]:
    getter = getattr(input_service, "backend_spec", None)
    value = getter(backend_id) if callable(getter) else None
    if isinstance(value, Mapping) and value:
        return dict(value)
    raise IOTransportContractError(
        TRANSPORT_PROVIDER_UNAVAILABLE,
        f"output backend {backend_id!r} is not registered by the active InputService",
    )


def preflight_output_transport(
    transport: OutputTransportResource,
    *,
    input_service: Any,
    actions: Iterable[str] = (),
    real_requested: bool,
    window_binding_present: bool,
) -> dict[str, Any]:
    spec = output_backend_spec(input_service, transport.backend_id)
    if real_requested and bool(spec.get("dry_run", True)):
        raise IOTransportContractError(
            TRANSPORT_CAPABILITY_MISMATCH,
            f"real input requested but OutputTransport {transport.transport_id!r} selects dry-run backend {transport.backend_id!r}",
        )
    authority_class = str(spec.get("actuation_authority_class", "") or "")
    target_scope = str(spec.get("actuation_target_scope", "") or "")
    if (authority_class == "targeted_os" or target_scope == "exact_window") and not window_binding_present:
        raise IOTransportContractError(
            TRANSPORT_CAPABILITY_MISMATCH,
            f"{transport.backend_id} OutputTransport requires one exact bound window target",
        )
    action_set = {str(item or "") for item in actions if str(item or "")}
    declared_actions = {str(item or "") for item in spec.get("supported_actions", []) if str(item or "")}
    unsupported_declared = sorted(action_set - declared_actions) if declared_actions else []
    if unsupported_declared:
        raise IOTransportContractError(
            TRANSPORT_CAPABILITY_MISMATCH,
            f"output backend {transport.backend_id!r} does not support actions {unsupported_declared!r}",
        )
    mouse_actions = {item for item in action_set if item.startswith("mouse_")}
    keyboard_actions = {
        item for item in action_set
        if item in {"key_press", "key_down", "key_up", "hotkey", "key_sequence", "type_text"}
    }
    if mouse_actions and not bool(spec.get("supports_mouse", False)):
        raise IOTransportContractError(
            TRANSPORT_CAPABILITY_MISMATCH,
            f"output backend {transport.backend_id!r} does not support mouse actions",
        )
    if keyboard_actions and not bool(spec.get("supports_keyboard", False)):
        raise IOTransportContractError(
            TRANSPORT_CAPABILITY_MISMATCH,
            f"output backend {transport.backend_id!r} does not support keyboard actions",
        )
    if "mouse_drag" in action_set and not bool(spec.get("supports_drag", False)):
        raise IOTransportContractError(TRANSPORT_CAPABILITY_MISMATCH, f"output backend {transport.backend_id!r} does not support drag")
    if "mouse_scroll" in action_set and not bool(spec.get("supports_scroll", False)):
        raise IOTransportContractError(TRANSPORT_CAPABILITY_MISMATCH, f"output backend {transport.backend_id!r} does not support scroll")
    if "type_text" in action_set and not bool(spec.get("supports_text", False)):
        raise IOTransportContractError(TRANSPORT_CAPABILITY_MISMATCH, f"output backend {transport.backend_id!r} does not support text")
    if {"hotkey", "key_sequence"}.intersection(action_set) and not bool(spec.get("supports_hotkey", False)):
        raise IOTransportContractError(TRANSPORT_CAPABILITY_MISMATCH, f"output backend {transport.backend_id!r} does not support hotkey/sequence")
    validator = getattr(input_service, "preflight_backend_transport_settings", None)
    if callable(validator):
        try:
            backend_settings = validator(transport.backend_id, dict(transport.settings or {}))
        except Exception as exc:
            raise IOTransportContractError(
                TRANSPORT_CAPABILITY_MISMATCH,
                f"output backend {transport.backend_id!r} transport settings rejected: {exc}",
            ) from exc
        if isinstance(backend_settings, Mapping) and backend_settings:
            spec = dict(spec)
            spec["transport_settings_preflight"] = dict(backend_settings)
    return spec


def validate_project_io_transport_bindings(
    project: "BlueprintV2Project", *, add_error: Callable[..., None] | None = None
) -> list[str]:
    errors: list[str] = []

    def report(exc: IOTransportContractError, *, node_id: str = "", port_id: str = "") -> None:
        if add_error is None:
            errors.append(str(exc))
        else:
            add_error(exc.code, str(exc), node_id=node_id, port_id=port_id)

    capture_ids: set[str] = set()
    output_ids: set[str] = set()
    for resource in project.resources:
        try:
            if resource.resource_type == CAPTURE_TRANSPORT_RESOURCE_TYPE:
                item = CaptureTransportResource.from_blueprint_resource(resource)
                if item.transport_id in capture_ids:
                    raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, f"duplicate CaptureTransport transport_id {item.transport_id!r}")
                capture_ids.add(item.transport_id)
            elif resource.resource_type == OUTPUT_TRANSPORT_RESOURCE_TYPE:
                item = OutputTransportResource.from_blueprint_resource(resource)
                if item.transport_id in output_ids:
                    raise IOTransportContractError(TRANSPORT_SCHEMA_INVALID, f"duplicate OutputTransport transport_id {item.transport_id!r}")
                output_ids.add(item.transport_id)
        except IOTransportContractError as exc:
            report(exc)

    for node in project.nodes:
        if node.spec == "orchestrator.scene_state_source":
            # Keep validation aligned with the compiler and CaptureSource
            # validator: a saved ObserverProfile is resolved before its legacy
            # capture_backend is used as the load-only CaptureTransport
            # authority.  Reading only the raw node-local perception_profile
            # would incorrectly reject historical projects whose node stores an
            # empty inline profile and references the real profile by
            # observer_profile_id (for example the V4.253 approved-model
            # fixture).
            profile = dict(node.params.get("perception_profile", {}) or {})
            observer_profile_id = str(node.params.get("observer_profile_id", "") or "").strip()
            if observer_profile_id:
                from automation_studio.model_resource_registry import (
                    ModelResourceContractError,
                    ModelResourceRegistry,
                    resolve_observer_profile_resource,
                )

                try:
                    resolved_profile = resolve_observer_profile_resource(
                        project,
                        observer_profile_id,
                        registry=ModelResourceRegistry.from_project(project),
                    )
                    profile = resolved_profile.profile.to_dict()
                except (ModelResourceContractError, TypeError, ValueError):
                    # ObserverProfile/model validation owns the structured
                    # diagnostic.  Do not fabricate a secondary
                    # CAPTURE_TRANSPORT_NOT_FOUND from an unresolved profile.
                    continue
            legacy = dict(profile.get("capture_backend", {}) or {})
            source_id = str(node.params.get("capture_source_id", "") or "").strip()
            has_capture_transport_edge = any(
                bool(edge.enabled)
                and edge.kind == "resource"
                and edge.dst_node == node.id
                and edge.dst_port == "capture_transport"
                for edge in project.edges
            )
            # SceneStateSource is also used by replay/fake providers.  Only
            # enforce CaptureTransport when a real CaptureSource/backend is
            # actually authored; otherwise unrelated saved blueprints remain
            # valid.
            if source_id or has_capture_transport_edge or str(legacy.get("provider_id", "") or "").strip():
                try:
                    transport = resolve_capture_transport_for_node(
                        project,
                        node_id=node.id,
                        legacy_capture_backend=legacy,
                    )
                    if source_id:
                        from automation_studio.capture_source_registry import CaptureSourceRegistry

                        source = CaptureSourceRegistry.from_project(project).resolve_source(source_id)
                        CaptureProviderRegistry.default().preflight(
                            transport,
                            source_kind=source.source_kind,
                            coordinate_space=source.coordinate_space,
                        )
                except IOTransportContractError as exc:
                    report(exc, node_id=node.id, port_id="capture_transport")
                except Exception as exc:
                    errors.append(str(exc))

        spec_ports = {"output_transport"}
        # The exact source resource is checked by the regular edge validator;
        # here we validate only nodes that actually expose/bind the port.
        has_transport_edge = any(
            bool(edge.enabled)
            and edge.kind == "resource"
            and edge.dst_node == node.id
            and edge.dst_port in spec_ports
            for edge in project.edges
        )
        if has_transport_edge:
            try:
                resolve_output_transport_for_node(
                    project,
                    node_id=node.id,
                )
            except IOTransportContractError as exc:
                report(exc, node_id=node.id, port_id="output_transport")
    return errors


__all__ = [
    "CAPTURE_TRANSPORT_RESOURCE_TYPE",
    "OUTPUT_TRANSPORT_RESOURCE_TYPE",
    "CAPTURE_TRANSPORT_SCHEMA",
    "OUTPUT_TRANSPORT_SCHEMA",
    "IO_TRANSPORT_FOUNDATION_CONTRACT",
    "IOTransportContractError",
    "CaptureTransportResource",
    "OutputTransportResource",
    "CaptureProviderDescriptor",
    "CaptureProviderRegistry",
    "bound_project_resource",
    "resolve_capture_transport_for_node",
    "resolve_output_transport_for_node",
    "output_backend_spec",
    "preflight_output_transport",
    "validate_project_io_transport_bindings",
]
