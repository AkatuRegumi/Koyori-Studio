from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Protocol

BACKEND_PLUGIN_CONTRACT = "backend_plugin_contract_v0_1"
BACKEND_PLUGIN_MANIFEST_SCHEMA = "backend_plugin_manifest_v0_1"
BACKEND_PROVIDER_DESCRIPTOR_SCHEMA = "backend_provider_descriptor_v0_1"
BACKEND_PROVIDER_STATUS_SCHEMA = "backend_provider_status_v0_1"
BACKEND_PLUGIN_REGISTRY_SCHEMA = "backend_plugin_registry_v0_1"
BACKEND_PLUGIN_AUDIT_SCHEMA = "backend_plugin_contract_audit_v0_1"

BACKEND_PLUGIN_CATEGORIES = ("capture", "recognition", "output")
BACKEND_PLUGIN_REGISTRATION_MODE = "host_explicit_only"

BACKEND_PLUGIN_FORBIDDEN_EXTENSION_KEYS = frozenset(
    {
        "node_specs",
        "nodespecs",
        "node_spec",
        "port_specs",
        "portspecs",
        "param_specs",
        "paramspecs",
        "runtime_ops",
        "runtime_op",
        "runtime_plan_ops",
        "runtime_plan_schema",
        "runtime_plan_extensions",
        "blueprint_schema",
        "blueprint_extensions",
        "blueprint_v2_extensions",
        "runner_extensions",
        "runner_hooks",
        "ui_plugins",
        "ui_extensions",
        "auto_discovery",
        "entry_points",
        "entrypoint",
        "pip_install",
        "dependency_install",
        "network_install",
        "model_download",
        "execution_dispatch",
        "execution_dispatch_added",
        "execute_hook",
        "dispatch_hooks",
        "plugin_loader",
    }
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,95}$")
_CAPABILITY_RE = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,127}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _bounded_json(value: Any, *, depth: int = 0) -> Any:
    if depth >= 6:
        return repr(value)[:256]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:4096]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 128:
                result["__truncated__"] = True
                break
            result[str(key)[:128]] = _bounded_json(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        result = [_bounded_json(item, depth=depth + 1) for item in items[:256]]
        if len(items) > 256:
            result.append("<truncated>")
        return result
    return repr(value)[:512]


def _iter_mapping_keys(value: Any) -> list[str]:
    keys: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            keys.append(str(key).strip().lower())
            keys.extend(_iter_mapping_keys(item))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            keys.extend(_iter_mapping_keys(item))
    return keys


def _validate_identifier(value: str, label: str) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return [f"{label} is empty"]
    if not _ID_RE.fullmatch(text):
        return [f"{label} must match {_ID_RE.pattern}: {text}"]
    return []


@dataclass(frozen=True)
class BackendProviderDescriptor:
    category: str
    provider_id: str
    label: str
    api_contract: str
    capabilities: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = BACKEND_PROVIDER_DESCRIPTOR_SCHEMA

    def validate(self) -> list[str]:
        errors: list[str] = []
        category = str(self.category or "").strip()
        if category not in BACKEND_PLUGIN_CATEGORIES:
            errors.append(f"unsupported provider category: {category}")
        errors.extend(_validate_identifier(self.provider_id, "provider_id"))
        if not str(self.label or "").strip():
            errors.append("provider label is empty")
        if not str(self.api_contract or "").strip():
            errors.append("provider api_contract is empty")
        for capability in self.capabilities:
            text = str(capability or "").strip()
            if not _CAPABILITY_RE.fullmatch(text):
                errors.append(f"invalid provider capability: {text}")
        forbidden = sorted(set(_iter_mapping_keys(self.metadata)) & BACKEND_PLUGIN_FORBIDDEN_EXTENSION_KEYS)
        if forbidden:
            errors.append("provider metadata requests forbidden host extensions: " + ", ".join(forbidden))
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "category": str(self.category),
            "provider_id": str(self.provider_id),
            "label": str(self.label),
            "api_contract": str(self.api_contract),
            "capabilities": [str(item) for item in self.capabilities],
            "metadata": _bounded_json(dict(self.metadata)),
        }


@dataclass(frozen=True)
class BackendPluginManifest:
    plugin_id: str
    label: str
    version: str
    providers: tuple[BackendProviderDescriptor, ...]
    contract: str = BACKEND_PLUGIN_CONTRACT
    registration_mode: str = BACKEND_PLUGIN_REGISTRATION_MODE
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = BACKEND_PLUGIN_MANIFEST_SCHEMA

    def validate(self) -> list[str]:
        errors: list[str] = []
        errors.extend(_validate_identifier(self.plugin_id, "plugin_id"))
        if not str(self.label or "").strip():
            errors.append("plugin label is empty")
        if not str(self.version or "").strip():
            errors.append("plugin version is empty")
        if self.contract != BACKEND_PLUGIN_CONTRACT:
            errors.append(f"unsupported plugin contract: {self.contract}")
        if self.registration_mode != BACKEND_PLUGIN_REGISTRATION_MODE:
            errors.append(f"unsupported registration mode: {self.registration_mode}")
        if not self.providers:
            errors.append("plugin has no providers")
        provider_keys: set[tuple[str, str]] = set()
        for provider in self.providers:
            errors.extend(f"provider {provider.provider_id}: {item}" for item in provider.validate())
            key = (str(provider.category), str(provider.provider_id))
            if key in provider_keys:
                errors.append(f"duplicate provider inside plugin: {key[0]}:{key[1]}")
            provider_keys.add(key)
        forbidden = sorted(set(_iter_mapping_keys(self.metadata)) & BACKEND_PLUGIN_FORBIDDEN_EXTENSION_KEYS)
        if forbidden:
            errors.append("plugin metadata requests forbidden host extensions: " + ", ".join(forbidden))
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "registration_mode": self.registration_mode,
            "plugin_id": str(self.plugin_id),
            "label": str(self.label),
            "version": str(self.version),
            "providers": [item.to_dict() for item in self.providers],
            "metadata": _bounded_json(dict(self.metadata)),
        }


@dataclass(frozen=True)
class BackendProviderStatus:
    plugin_id: str
    category: str
    provider_id: str
    available: bool
    detail: str = ""
    error_code: str = ""
    capabilities: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = BACKEND_PROVIDER_STATUS_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "plugin_id": str(self.plugin_id),
            "category": str(self.category),
            "provider_id": str(self.provider_id),
            "available": bool(self.available),
            "detail": str(self.detail),
            "error_code": str(self.error_code),
            "capabilities": [str(item) for item in self.capabilities],
            "metadata": _bounded_json(dict(self.metadata)),
        }


class BackendPlugin(Protocol):
    def plugin_manifest(self) -> BackendPluginManifest:
        ...

    def probe_provider(self, category: str, provider_id: str) -> BackendProviderStatus:
        ...


class BackendPluginRegistry:
    """Explicit host-owned registry for optional backend implementations.

    The registry intentionally does not scan entry points, plugin folders or the
    network.  It does not import a plugin by name and it cannot extend NodeSpec,
    Blueprint v2, RuntimePlan or Runner.  A host must construct a plugin object
    and pass it to :meth:`register` explicitly.
    """

    def __init__(self, plugins: list[BackendPlugin] | tuple[BackendPlugin, ...] | None = None) -> None:
        self._plugins: dict[str, BackendPlugin] = {}
        self._manifests: dict[str, BackendPluginManifest] = {}
        self._providers: dict[tuple[str, str], tuple[str, BackendProviderDescriptor]] = {}
        for plugin in plugins or ():
            self.register(plugin)

    @property
    def auto_discovery_enabled(self) -> bool:
        return False

    @property
    def entry_point_loading_enabled(self) -> bool:
        return False

    @property
    def dependency_installation_enabled(self) -> bool:
        return False

    @property
    def blueprint_extension_enabled(self) -> bool:
        return False

    @property
    def runtime_plan_extension_enabled(self) -> bool:
        return False

    def register(self, plugin: BackendPlugin) -> BackendPluginManifest:
        manifest = plugin.plugin_manifest()
        if not isinstance(manifest, BackendPluginManifest):
            raise TypeError("plugin_manifest() must return BackendPluginManifest")
        errors = manifest.validate()
        if errors:
            raise ValueError("invalid backend plugin manifest: " + "; ".join(errors))
        if manifest.plugin_id in self._plugins:
            raise ValueError(f"duplicate backend plugin_id: {manifest.plugin_id}")
        for provider in manifest.providers:
            key = (provider.category, provider.provider_id)
            if key in self._providers:
                owner = self._providers[key][0]
                raise ValueError(
                    f"duplicate backend provider {provider.category}:{provider.provider_id}; already owned by {owner}"
                )
        self._plugins[manifest.plugin_id] = plugin
        self._manifests[manifest.plugin_id] = manifest
        for provider in manifest.providers:
            self._providers[(provider.category, provider.provider_id)] = (manifest.plugin_id, provider)
        return manifest

    def unregister(self, plugin_id: str) -> bool:
        key = str(plugin_id or "").strip()
        manifest = self._manifests.pop(key, None)
        self._plugins.pop(key, None)
        if manifest is None:
            return False
        for provider in manifest.providers:
            self._providers.pop((provider.category, provider.provider_id), None)
        return True

    def resolve(self, category: str, provider_id: str) -> tuple[BackendPlugin, BackendProviderDescriptor]:
        key = (str(category or "").strip(), str(provider_id or "").strip())
        owner = self._providers.get(key)
        if owner is None:
            raise KeyError(f"backend provider not registered: {key[0]}:{key[1]}")
        plugin_id, descriptor = owner
        return self._plugins[plugin_id], descriptor

    def probe(self, category: str, provider_id: str) -> BackendProviderStatus:
        try:
            plugin, descriptor = self.resolve(category, provider_id)
        except KeyError as exc:
            return BackendProviderStatus(
                plugin_id="",
                category=str(category or ""),
                provider_id=str(provider_id or ""),
                available=False,
                detail=str(exc),
                error_code="provider_not_registered",
            )
        owner = self._providers[(descriptor.category, descriptor.provider_id)][0]
        try:
            status = plugin.probe_provider(descriptor.category, descriptor.provider_id)
            if not isinstance(status, BackendProviderStatus):
                raise TypeError("probe_provider() must return BackendProviderStatus")
            if status.plugin_id != owner or status.category != descriptor.category or status.provider_id != descriptor.provider_id:
                raise ValueError("provider probe identity does not match registered descriptor")
            return status
        except Exception as exc:
            return BackendProviderStatus(
                plugin_id=owner,
                category=descriptor.category,
                provider_id=descriptor.provider_id,
                available=False,
                detail=f"{type(exc).__name__}: {exc}",
                error_code="plugin_probe_failed",
                capabilities=descriptor.capabilities,
            )

    def provider_ids(self, category: str | None = None) -> list[str]:
        selected = []
        for (provider_category, provider_id), (_owner, _descriptor) in sorted(self._providers.items()):
            if category is None or provider_category == category:
                selected.append(f"{provider_category}:{provider_id}")
        return selected

    def manifest(self, *, include_probe: bool = False) -> dict[str, Any]:
        plugins = [self._manifests[key].to_dict() for key in sorted(self._manifests)]
        providers: list[dict[str, Any]] = []
        for (category, provider_id), (plugin_id, descriptor) in sorted(self._providers.items()):
            item = descriptor.to_dict()
            item["plugin_id"] = plugin_id
            if include_probe:
                item["status"] = self.probe(category, provider_id).to_dict()
            providers.append(item)
        return {
            "schema_version": BACKEND_PLUGIN_REGISTRY_SCHEMA,
            "contract": BACKEND_PLUGIN_CONTRACT,
            "registration_mode": BACKEND_PLUGIN_REGISTRATION_MODE,
            "categories": list(BACKEND_PLUGIN_CATEGORIES),
            "plugin_count": len(plugins),
            "provider_count": len(providers),
            "plugins": plugins,
            "providers": providers,
            "boundaries": {
                "host_explicit_registration_only": True,
                "auto_discovery_enabled": False,
                "entry_point_loading_enabled": False,
                "filesystem_plugin_scan_enabled": False,
                "dependency_installation_enabled": False,
                "network_install_enabled": False,
                "blueprint_v2_extension_enabled": False,
                "nodespec_extension_enabled": False,
                "runtime_plan_extension_enabled": False,
                "runner_extension_enabled": False,
                "ui_extension_enabled": False,
                "plugin_objects_serialized": False,
                "execution_dispatch_added": False,
            },
        }


def build_builtin_contract_bridge_plugin() -> "StaticBackendPlugin":
    """Describe current host-owned backend surfaces without changing dispatch.

    This bridge is metadata only.  OCR, YOLO, capture and output continue to use
    their existing category-specific registries/services.  The generic plugin
    registry merely proves that an embedding host can expose those providers
    through one narrow manifest without granting schema or execution hooks.
    """

    from automation_studio.runtime_plan.capture_contract import CAPTURE_PROVIDER_SPLIT_CONTRACT
    from automation_studio.runtime_adapters.ocr_backend_registry import OCR_HOST_BACKEND_ADAPTER_CONTRACT
    from automation_studio.runtime_adapters.yolo_backend_registry import YOLO_HOST_BACKEND_ADAPTER_CONTRACT

    manifest = BackendPluginManifest(
        plugin_id="automation_studio.builtin_contracts",
        label="Automation Studio Built-in Backend Contract Bridge",
        version="1.0.0",
        providers=(
            BackendProviderDescriptor(
                "capture",
                "host.capture",
                "Host Capture Providers",
                CAPTURE_PROVIDER_SPLIT_CONTRACT,
                ("frame.bytes", "frame.metadata", "host.dispatch"),
                {"execution_owner": "capture_service_or_headless_capture_provider"},
            ),
            BackendProviderDescriptor(
                "recognition",
                "host.ocr",
                "Host OCR Providers",
                OCR_HOST_BACKEND_ADAPTER_CONTRACT,
                ("recognition.ocr", "recognition.read_only", "host.dispatch"),
                {"execution_owner": "OCRBackendRegistry"},
            ),
            BackendProviderDescriptor(
                "recognition",
                "host.yolo",
                "Host YOLO Providers",
                YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
                ("recognition.yolo", "recognition.read_only", "host.dispatch"),
                {"execution_owner": "YOLOBackendRegistry"},
            ),
            BackendProviderDescriptor(
                "output",
                "host.output",
                "Host Output Providers",
                "output_backend_spec_v1",
                ("output.dry_run", "output.explicit_authority", "host.dispatch"),
                {"execution_owner": "InputService"},
            ),
        ),
        metadata={
            "bridge_only": True,
            "blueprint_v2_unchanged": True,
            "runtime_plan_unchanged": True,
        },
    )
    return StaticBackendPlugin(manifest)


class StaticBackendPlugin:
    """Small metadata/probe plugin used by tests and embedding hosts.

    It deliberately has no generic execute method. Category-specific execution
    remains owned by existing capture/OCR/YOLO/output contracts.
    """

    def __init__(
        self,
        manifest: BackendPluginManifest,
        statuses: dict[tuple[str, str], BackendProviderStatus] | None = None,
        *,
        probe_exception: Exception | None = None,
    ) -> None:
        self._manifest = manifest
        self._statuses = dict(statuses or {})
        self._probe_exception = probe_exception

    def plugin_manifest(self) -> BackendPluginManifest:
        return self._manifest

    def probe_provider(self, category: str, provider_id: str) -> BackendProviderStatus:
        if self._probe_exception is not None:
            raise self._probe_exception
        key = (str(category), str(provider_id))
        status = self._statuses.get(key)
        if status is not None:
            return status
        descriptor = next(
            (item for item in self._manifest.providers if item.category == key[0] and item.provider_id == key[1]),
            None,
        )
        if descriptor is None:
            raise KeyError(f"provider not declared by plugin: {key[0]}:{key[1]}")
        return BackendProviderStatus(
            plugin_id=self._manifest.plugin_id,
            category=descriptor.category,
            provider_id=descriptor.provider_id,
            available=True,
            detail="static provider ready",
            capabilities=descriptor.capabilities,
        )


@dataclass(frozen=True)
class BackendPluginScenario:
    name: str
    ok: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BackendPluginAuditReport:
    ok: bool
    scenarios: tuple[BackendPluginScenario, ...]
    registry: dict[str, Any]
    generated_at: str = field(default_factory=_utc_now)
    schema_version: str = BACKEND_PLUGIN_AUDIT_SCHEMA
    contract: str = BACKEND_PLUGIN_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": bool(self.ok),
            "generated_at": self.generated_at,
            "scenarios": [item.to_dict() for item in self.scenarios],
            "registry": _bounded_json(self.registry),
        }


def _self_test_manifest(plugin_id: str = "selftest.plugin") -> BackendPluginManifest:
    return BackendPluginManifest(
        plugin_id=plugin_id,
        label="Backend Plugin Contract Self-test",
        version="1.0.0",
        providers=(
            BackendProviderDescriptor(
                "capture",
                "selftest.capture",
                "Self-test Capture",
                "capture_provider_split_headless_frame_contract_v0_1",
                ("frame.bytes", "frame.metadata"),
            ),
            BackendProviderDescriptor(
                "recognition",
                "selftest.recognition",
                "Self-test Recognition",
                "recognition_result_v1",
                ("recognition.read_only",),
            ),
            BackendProviderDescriptor(
                "output",
                "selftest.output",
                "Self-test Output",
                "output_backend_spec_v1",
                ("output.dry_run",),
            ),
        ),
        metadata={"vendor": "automation_studio_self_test", "host_injected": True},
    )


def run_backend_plugin_contract_self_test() -> BackendPluginAuditReport:
    scenarios: list[BackendPluginScenario] = []
    manifest = _self_test_manifest()
    plugin = StaticBackendPlugin(manifest)
    registry = BackendPluginRegistry()

    registered = registry.register(plugin)
    scenarios.append(BackendPluginScenario("explicit_host_registration", registered.plugin_id == manifest.plugin_id, registered.plugin_id))
    scenarios.append(
        BackendPluginScenario(
            "all_three_backend_categories_declared",
            set(item.category for item in manifest.providers) == set(BACKEND_PLUGIN_CATEGORIES),
            ",".join(sorted(item.category for item in manifest.providers)),
        )
    )
    resolved = all(registry.resolve(item.category, item.provider_id)[1] == item for item in manifest.providers)
    scenarios.append(BackendPluginScenario("provider_resolution_is_explicit", resolved, str(registry.provider_ids())))
    probed = all(registry.probe(item.category, item.provider_id).available for item in manifest.providers)
    scenarios.append(BackendPluginScenario("provider_probe_success", probed, "all static providers available"))

    duplicate_plugin_rejected = False
    try:
        registry.register(plugin)
    except ValueError:
        duplicate_plugin_rejected = True
    scenarios.append(BackendPluginScenario("duplicate_plugin_rejected", duplicate_plugin_rejected, "duplicate plugin_id is fail-closed"))

    duplicate_provider_rejected = False
    duplicate_provider_manifest = BackendPluginManifest(
        plugin_id="selftest.other",
        label="Duplicate Provider",
        version="1.0.0",
        providers=(manifest.providers[0],),
    )
    try:
        registry.register(StaticBackendPlugin(duplicate_provider_manifest))
    except ValueError:
        duplicate_provider_rejected = True
    scenarios.append(BackendPluginScenario("duplicate_provider_rejected", duplicate_provider_rejected, "category/provider ownership is unique"))

    invalid_contract_rejected = False
    invalid_contract_manifest = BackendPluginManifest(
        plugin_id="selftest.invalidcontract",
        label="Invalid Contract",
        version="1",
        providers=(manifest.providers[0],),
        contract="backend_plugin_contract_v999",
    )
    try:
        BackendPluginRegistry([StaticBackendPlugin(invalid_contract_manifest)])
    except ValueError:
        invalid_contract_rejected = True
    scenarios.append(BackendPluginScenario("unknown_contract_rejected", invalid_contract_rejected, "contract version must match exactly"))

    invalid_category_rejected = False
    invalid_category_manifest = BackendPluginManifest(
        plugin_id="selftest.invalidcategory",
        label="Invalid Category",
        version="1",
        providers=(BackendProviderDescriptor("training", "selftest.train", "Train", "training_v0"),),
    )
    try:
        BackendPluginRegistry([StaticBackendPlugin(invalid_category_manifest)])
    except ValueError:
        invalid_category_rejected = True
    scenarios.append(BackendPluginScenario("unknown_category_rejected", invalid_category_rejected, "training is not a runtime backend category"))

    forbidden_extension_rejected = False
    forbidden_manifest = BackendPluginManifest(
        plugin_id="selftest.forbidden",
        label="Forbidden Extension",
        version="1",
        providers=(manifest.providers[0],),
        metadata={"runtime_ops": ["plugin.custom_op"]},
    )
    try:
        BackendPluginRegistry([StaticBackendPlugin(forbidden_manifest)])
    except ValueError:
        forbidden_extension_rejected = True
    scenarios.append(
        BackendPluginScenario(
            "blueprint_runtime_extension_request_rejected",
            forbidden_extension_rejected,
            "plugins cannot add NodeSpec or RuntimePlan operations",
        )
    )

    failing_manifest = BackendPluginManifest(
        plugin_id="selftest.failing",
        label="Failing Probe",
        version="1",
        providers=(
            BackendProviderDescriptor("recognition", "selftest.fail", "Fail", "recognition_result_v1"),
        ),
    )
    failing_registry = BackendPluginRegistry([StaticBackendPlugin(failing_manifest, probe_exception=RuntimeError("boom"))])
    failure_status = failing_registry.probe("recognition", "selftest.fail")
    scenarios.append(
        BackendPluginScenario(
            "plugin_probe_exception_isolated",
            not failure_status.available and failure_status.error_code == "plugin_probe_failed",
            failure_status.detail,
        )
    )

    missing = registry.probe("recognition", "missing")
    scenarios.append(
        BackendPluginScenario(
            "unregistered_provider_fails_closed",
            not missing.available and missing.error_code == "provider_not_registered",
            missing.detail,
        )
    )

    registry_manifest = registry.manifest(include_probe=True)
    boundaries = registry_manifest.get("boundaries", {})
    no_discovery = (
        boundaries.get("host_explicit_registration_only") is True
        and boundaries.get("auto_discovery_enabled") is False
        and boundaries.get("entry_point_loading_enabled") is False
        and boundaries.get("dependency_installation_enabled") is False
    )
    scenarios.append(BackendPluginScenario("no_auto_discovery_or_install", no_discovery, json.dumps(boundaries, sort_keys=True)))

    schema_protected = all(
        boundaries.get(key) is False
        for key in (
            "blueprint_v2_extension_enabled",
            "nodespec_extension_enabled",
            "runtime_plan_extension_enabled",
            "runner_extension_enabled",
            "ui_extension_enabled",
            "execution_dispatch_added",
        )
    )
    scenarios.append(BackendPluginScenario("host_protocol_shapes_protected", schema_protected, "Blueprint v2 / RuntimePlan / Runner remain host-owned"))

    serialized = json.dumps(registry_manifest, ensure_ascii=False, sort_keys=True)
    object_not_serialized = "StaticBackendPlugin" not in serialized and "_plugins" not in serialized
    scenarios.append(BackendPluginScenario("plugin_objects_not_serialized", object_not_serialized, f"manifest_bytes={len(serialized.encode('utf-8'))}"))

    bridge_registry = BackendPluginRegistry([build_builtin_contract_bridge_plugin()])
    bridge_manifest = bridge_registry.manifest(include_probe=True)
    bridge_ok = (
        bridge_manifest.get("plugin_count") == 1
        and bridge_manifest.get("provider_count") == 4
        and set(bridge_registry.provider_ids())
        == {"capture:host.capture", "recognition:host.ocr", "recognition:host.yolo", "output:host.output"}
        and bridge_manifest.get("boundaries", {}).get("execution_dispatch_added") is False
    )
    scenarios.append(
        BackendPluginScenario(
            "builtin_contract_bridge_is_metadata_only",
            bridge_ok,
            str(bridge_registry.provider_ids()),
        )
    )

    cleanup_registry = BackendPluginRegistry([StaticBackendPlugin(_self_test_manifest("selftest.cleanup"))])
    removed = cleanup_registry.unregister("selftest.cleanup")
    cleanup_ok = removed and cleanup_registry.provider_ids() == [] and cleanup_registry.manifest()["plugin_count"] == 0
    scenarios.append(BackendPluginScenario("unregister_cleans_provider_index", cleanup_ok, str(cleanup_registry.provider_ids())))

    ok = all(item.ok for item in scenarios)
    return BackendPluginAuditReport(ok=ok, scenarios=tuple(scenarios), registry=registry_manifest)


def validate_backend_plugin_contract(report: BackendPluginAuditReport) -> list[str]:
    errors: list[str] = []
    if report.contract != BACKEND_PLUGIN_CONTRACT:
        errors.append(f"unexpected contract: {report.contract}")
    if report.schema_version != BACKEND_PLUGIN_AUDIT_SCHEMA:
        errors.append(f"unexpected schema: {report.schema_version}")
    if len(report.scenarios) < 15:
        errors.append(f"expected at least 15 scenarios, got {len(report.scenarios)}")
    for scenario in report.scenarios:
        if not scenario.ok:
            errors.append(f"scenario failed: {scenario.name}: {scenario.detail}")
    boundaries = report.registry.get("boundaries", {}) if isinstance(report.registry, dict) else {}
    required_false = (
        "auto_discovery_enabled",
        "entry_point_loading_enabled",
        "dependency_installation_enabled",
        "blueprint_v2_extension_enabled",
        "nodespec_extension_enabled",
        "runtime_plan_extension_enabled",
        "runner_extension_enabled",
        "ui_extension_enabled",
        "execution_dispatch_added",
    )
    for key in required_false:
        if boundaries.get(key) is not False:
            errors.append(f"boundary must remain false: {key}")
    if boundaries.get("host_explicit_registration_only") is not True:
        errors.append("host_explicit_registration_only must be true")
    if report.ok is not (len(errors) == 0):
        errors.append(f"report.ok mismatch: ok={report.ok} errors={len(errors)}")
    return errors


def render_backend_plugin_contract(report: BackendPluginAuditReport) -> str:
    lines = [
        "Automation Studio Backend Plugin Contract Foundation v0.1",
        "========================================================",
        f"Schema: {report.schema_version}",
        f"Contract: {report.contract}",
        f"OK: {report.ok}",
        f"Generated: {report.generated_at}",
        f"Plugins: {report.registry.get('plugin_count', 0)}",
        f"Providers: {report.registry.get('provider_count', 0)}",
        f"Categories: {', '.join(report.registry.get('categories', []))}",
        "Boundaries:",
    ]
    for key, value in sorted((report.registry.get("boundaries") or {}).items()):
        lines.append(f"  {key}={value}")
    lines.append("Scenarios:")
    for item in report.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name}: {item.detail}")
    return "\n".join(lines) + "\n"


def write_backend_plugin_contract(report: BackendPluginAuditReport, output_dir: str | Path) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / "backend_plugin_contract.json"
    text_path = root / "backend_plugin_contract.txt"
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_backend_plugin_contract(report), encoding="utf-8")
    return json_path, text_path
