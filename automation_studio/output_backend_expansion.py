from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Iterable

from automation_studio.backend_plugin_contract import (
    BackendPluginManifest,
    BackendPluginRegistry,
    BackendProviderDescriptor,
    StaticBackendPlugin,
)
from automation_studio.runtime_plan.controlled_real_input import CONTROLLED_REAL_INPUT_CONTRACT
from automation_studio.runtime_plan.real_input_authorization import REAL_INPUT_AUTHORIZATION_CONTRACT
from automation_studio.services.input_service import InputService


OUTPUT_BACKEND_EXPANSION_CONTRACT = "output_backend_expansion_foundation_v0_1"
OUTPUT_BACKEND_CATALOG_SCHEMA = "output_backend_provider_catalog_v0_1"
OUTPUT_BACKEND_DESCRIPTOR_SCHEMA = "output_backend_provider_descriptor_v0_1"
OUTPUT_BACKEND_PREFLIGHT_SCHEMA = "output_backend_dispatch_preflight_v0_1"
OUTPUT_BACKEND_AUDIT_SCHEMA = "output_backend_expansion_audit_v0_1"
OUTPUT_BACKEND_SPEC_SCHEMA = "output_backend_spec_v1"
OUTPUT_BACKEND_DEFAULT = "dry_run"
OUTPUT_BACKEND_REGISTRATION_MODE = "host_explicit_only"

KNOWN_AUTHORIZATION_CONTRACTS = {
    REAL_INPUT_AUTHORIZATION_CONTRACT,
    CONTROLLED_REAL_INPUT_CONTRACT,
}

_ACTION_CAPABILITY: dict[str, str] = {
    "mouse_move": "mouse",
    "mouse_move_relative": "relative_mouse",
    "mouse_click": "mouse",
    "mouse_double_click": "mouse",
    "mouse_press": "mouse",
    "mouse_down": "mouse",
    "mouse_up": "mouse",
    "mouse_drag": "drag",
    "mouse_scroll": "scroll",
    "key_press": "keyboard",
    "key_down": "keyboard",
    "key_up": "keyboard",
    "hotkey": "hotkey",
    "key_sequence": "keyboard",
    "type_text": "text",
    "external_capability_invoke": "external_capability",
}

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _bounded_json(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "<depth-limit>"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _bounded_json(v, depth=depth + 1) for k, v in list(value.items())[:128]}
    if isinstance(value, (list, tuple, set)):
        return [_bounded_json(v, depth=depth + 1) for v in list(value)[:128]]
    return str(value)


@dataclass(frozen=True)
class OutputBackendProviderDescriptor:
    backend_id: str
    description: str
    capabilities: tuple[str, ...]
    dry_run: bool
    background: bool
    cursor_seized: bool
    requires_admin: bool
    requires_foreground: bool
    risk_level: str
    actuation_authority_class: str = ""
    actuation_ownership_domain: str = ""
    actuation_target_scope: str = ""
    execution_owner: str = "InputService"
    registration_mode: str = OUTPUT_BACKEND_REGISTRATION_MODE
    schema_version: str = OUTPUT_BACKEND_DESCRIPTOR_SCHEMA
    source_spec_schema: str = OUTPUT_BACKEND_SPEC_SCHEMA

    @property
    def real_output(self) -> bool:
        return not self.dry_run

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["capabilities"] = list(self.capabilities)
        payload["real_output"] = self.real_output
        return payload


@dataclass(frozen=True)
class OutputBackendPreflight:
    ok: bool
    eligible: bool
    backend_id: str
    action: str
    required_capability: str
    phase: str
    error_code: str = ""
    detail: str = ""
    provider: dict[str, Any] = field(default_factory=dict)
    authorization: dict[str, Any] = field(default_factory=dict)
    preflight_only: bool = True
    execution_enabled: bool = False
    dispatcher_called: bool = False
    real_input_dispatched: bool = False
    dry_run_default_preserved: bool = True
    schema_version: str = OUTPUT_BACKEND_PREFLIGHT_SCHEMA
    contract: str = OUTPUT_BACKEND_EXPANSION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return _bounded_json(asdict(self))


class OutputBackendCatalog:
    """Read-only catalog for host-owned OutputBackend implementations.

    The catalog never dispatches input. It only normalizes the existing
    InputService specs, checks action capabilities and verifies that real output
    has an already-issued authorization decision from the existing gates.
    """

    def __init__(self, providers: Iterable[OutputBackendProviderDescriptor]) -> None:
        self._providers: dict[str, OutputBackendProviderDescriptor] = {}
        for provider in providers:
            backend_id = str(provider.backend_id or "").strip()
            if not backend_id:
                raise ValueError("output backend_id is required")
            if backend_id in self._providers:
                raise ValueError(f"duplicate output backend_id: {backend_id}")
            if provider.source_spec_schema != OUTPUT_BACKEND_SPEC_SCHEMA:
                raise ValueError(
                    f"unsupported output backend spec schema: {provider.source_spec_schema}"
                )
            self._providers[backend_id] = provider
        default = self._providers.get(OUTPUT_BACKEND_DEFAULT)
        if default is None:
            raise ValueError("dry_run output backend is required")
        if not default.dry_run or default.risk_level != "safe":
            raise ValueError("dry_run output backend must remain safe and non-real")

    @classmethod
    def from_input_service(cls, service: InputService | None = None) -> "OutputBackendCatalog":
        input_service = service or InputService()
        providers: list[OutputBackendProviderDescriptor] = []
        for spec in input_service.available_backends():
            schema = str(spec.get("schema_version", "") or "")
            if schema != OUTPUT_BACKEND_SPEC_SCHEMA:
                raise ValueError(f"unsupported output backend spec schema: {schema or '<missing>'}")
            capabilities = tuple(
                str(item)
                for item in spec.get("capabilities", []) or []
                if str(item)
            )
            providers.append(
                OutputBackendProviderDescriptor(
                    backend_id=str(spec.get("backend_id", "") or ""),
                    description=str(spec.get("description", "") or ""),
                    capabilities=capabilities,
                    dry_run=bool(spec.get("dry_run", True)),
                    background=bool(spec.get("background", False)),
                    cursor_seized=bool(spec.get("cursor_seized", False)),
                    requires_admin=bool(spec.get("requires_admin", False)),
                    requires_foreground=bool(spec.get("requires_foreground", False)),
                    risk_level=str(spec.get("risk_level", "unknown") or "unknown"),
                    actuation_authority_class=str(spec.get("actuation_authority_class", "") or ""),
                    actuation_ownership_domain=str(spec.get("actuation_ownership_domain", "") or ""),
                    actuation_target_scope=str(spec.get("actuation_target_scope", "") or ""),
                )
            )
        return cls(providers)

    @property
    def default_backend_id(self) -> str:
        return OUTPUT_BACKEND_DEFAULT

    def provider_ids(self) -> list[str]:
        return sorted(self._providers)

    def resolve(self, backend_id: str) -> OutputBackendProviderDescriptor | None:
        return self._providers.get(str(backend_id or ""))

    def manifest(self) -> dict[str, Any]:
        return {
            "schema_version": OUTPUT_BACKEND_CATALOG_SCHEMA,
            "contract": OUTPUT_BACKEND_EXPANSION_CONTRACT,
            "registration_mode": OUTPUT_BACKEND_REGISTRATION_MODE,
            "default_backend_id": self.default_backend_id,
            "provider_count": len(self._providers),
            "providers": [self._providers[key].to_dict() for key in sorted(self._providers)],
            "boundaries": {
                "host_owned_only": True,
                "preflight_only": True,
                "dispatch_added": False,
                "plugin_auto_discovery": False,
                "blueprint_v2_changed": False,
                "runtime_plan_changed": False,
                "runner_semantics_changed": False,
                "dry_run_default_preserved": True,
                "existing_real_input_authorization_required": True,
            },
        }

    def preflight(
        self,
        *,
        backend_id: str = OUTPUT_BACKEND_DEFAULT,
        action: str,
        real_input_enabled: bool = False,
        authorization: dict[str, Any] | None = None,
    ) -> OutputBackendPreflight:
        requested_backend = str(backend_id or OUTPUT_BACKEND_DEFAULT)
        requested_action = str(action or "")
        required = _ACTION_CAPABILITY.get(requested_action, "")
        provider = self.resolve(requested_backend)
        if provider is None:
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "catalog",
                "output_backend_not_registered",
                f"output backend is not registered: {requested_backend}",
            )
        provider_payload = provider.to_dict()
        if not required:
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "capability",
                "output_action_unknown",
                f"unknown output action: {requested_action or '<empty>'}",
                provider=provider_payload,
            )
        if required not in provider.capabilities:
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "capability",
                "output_action_capability_unsupported",
                f"backend {requested_backend} does not support capability={required}",
                provider=provider_payload,
            )
        if provider.dry_run:
            return OutputBackendPreflight(
                True,
                True,
                requested_backend,
                requested_action,
                required,
                "ready",
                detail="dry-run provider is ready; no real output will be dispatched by this preflight",
                provider=provider_payload,
                dry_run_default_preserved=True,
            )
        if not bool(real_input_enabled):
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "authorization",
                "output_real_input_not_enabled",
                "real output backend requires explicit real_input_enabled",
                provider=provider_payload,
                dry_run_default_preserved=True,
            )
        auth = dict(authorization or {})
        contract = str(auth.get("contract", "") or "")
        if not auth:
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "authorization",
                "output_authorization_missing",
                "real output requires an existing real-input authorization decision",
                provider=provider_payload,
                dry_run_default_preserved=True,
            )
        if contract not in KNOWN_AUTHORIZATION_CONTRACTS:
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "authorization",
                "output_authorization_contract_unknown",
                f"unknown authorization contract: {contract or '<missing>'}",
                provider=provider_payload,
                authorization=_bounded_json(auth),
                dry_run_default_preserved=True,
            )
        if not bool(auth.get("authorization_granted", auth.get("eligible", False))):
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "authorization",
                "output_authorization_rejected",
                str(auth.get("rejection_reason", "") or "authorization decision rejected real output"),
                provider=provider_payload,
                authorization=_bounded_json(auth),
                dry_run_default_preserved=True,
            )
        auth_backend = str(auth.get("requested_backend", auth.get("backend", "")) or "")
        if auth_backend != requested_backend:
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "authorization",
                "output_authorization_backend_mismatch",
                f"authorization backend={auth_backend or '<missing>'} does not match requested backend={requested_backend}",
                provider=provider_payload,
                authorization=_bounded_json(auth),
                dry_run_default_preserved=True,
            )
        auth_action = str(auth.get("requested_action", auth.get("action", "")) or "")
        if auth_action != requested_action:
            return OutputBackendPreflight(
                False,
                False,
                requested_backend,
                requested_action,
                required,
                "authorization",
                "output_authorization_action_mismatch",
                f"authorization action={auth_action or '<missing>'} does not match requested action={requested_action}",
                provider=provider_payload,
                authorization=_bounded_json(auth),
                dry_run_default_preserved=True,
            )
        return OutputBackendPreflight(
            True,
            True,
            requested_backend,
            requested_action,
            required,
            "ready",
            detail="existing real-input authorization accepted; this foundation remains preflight-only",
            provider=provider_payload,
            authorization=_bounded_json(auth),
            dry_run_default_preserved=True,
        )


def build_builtin_output_provider_plugin(
    catalog: OutputBackendCatalog | None = None,
) -> StaticBackendPlugin:
    output_catalog = catalog or OutputBackendCatalog.from_input_service()
    providers = tuple(
        BackendProviderDescriptor(
            "output",
            f"host.output.{item.backend_id}",
            item.description or item.backend_id,
            OUTPUT_BACKEND_SPEC_SCHEMA,
            tuple(f"output.{capability}" for capability in item.capabilities)
            + (("output.dry_run",) if item.dry_run else ("output.explicit_authority",)),
            {
                "execution_owner": item.execution_owner,
                "backend_id": item.backend_id,
                "dry_run": item.dry_run,
                "risk_level": item.risk_level,
                "preflight_only": True,
            },
        )
        for item in (
            output_catalog.resolve(key) for key in output_catalog.provider_ids()
        )
        if item is not None
    )
    manifest = BackendPluginManifest(
        plugin_id="automation_studio.builtin_output_providers",
        label="Automation Studio Built-in Output Provider Catalog",
        version="1.0.0",
        providers=providers,
        metadata={
            "host_owned": True,
            "preflight_only": True,
            "blueprint_v2_unchanged": True,
            "runtime_plan_unchanged": True,
            "runner_semantics_unchanged": True,
        },
    )
    return StaticBackendPlugin(manifest)


@dataclass(frozen=True)
class OutputBackendScenario:
    name: str
    ok: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OutputBackendAuditReport:
    ok: bool
    scenarios: tuple[OutputBackendScenario, ...]
    catalog: dict[str, Any]
    plugin_registry: dict[str, Any]
    generated_at: str = field(default_factory=_utc_now)
    schema_version: str = OUTPUT_BACKEND_AUDIT_SCHEMA
    contract: str = OUTPUT_BACKEND_EXPANSION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": bool(self.ok),
            "generated_at": self.generated_at,
            "scenarios": [item.to_dict() for item in self.scenarios],
            "catalog": _bounded_json(self.catalog),
            "plugin_registry": _bounded_json(self.plugin_registry),
        }


def _authorization(
    *,
    backend: str = "bound_foreground_pyautogui",
    action: str = "mouse_click",
    granted: bool = True,
    contract: str = CONTROLLED_REAL_INPUT_CONTRACT,
) -> dict[str, Any]:
    return {
        "schema_version": "output_backend_expansion_selftest_authorization_v0_1",
        "contract": contract,
        "eligible": bool(granted),
        "authorization_granted": bool(granted),
        "requested_backend": backend,
        "requested_action": action,
        "rejection_reason": "" if granted else "selftest_rejected",
        "preflight_only": True,
        "real_input_dispatched": False,
    }


def run_output_backend_expansion_self_test() -> OutputBackendAuditReport:
    scenarios: list[OutputBackendScenario] = []
    catalog = OutputBackendCatalog.from_input_service()
    ids = catalog.provider_ids()
    scenarios.append(
        OutputBackendScenario(
            "host_output_backends_catalogued",
            ids == [
                "activate_foreground_pyautogui",
                "bound_foreground_pyautogui",
                "bound_foreground_pynput",
                "bound_foreground_sendinput_scancode",
                "bound_foreground_sendinput_scancode_pyautogui",
                "current_foreground_pyautogui",
                "current_foreground_pynput",
                "current_foreground_sendinput_scancode",
                "dry_run",
                "external_native_capability",
                "foreground_pyautogui",
                "targeted_win32_message",
                "windows_ui_automation",
            ],
            ",".join(ids),
        )
    )
    default = catalog.resolve(catalog.default_backend_id)
    scenarios.append(
        OutputBackendScenario(
            "dry_run_is_stable_default",
            default is not None and default.dry_run and default.risk_level == "safe",
            catalog.default_backend_id,
        )
    )
    manifest = catalog.manifest()
    scenarios.append(
        OutputBackendScenario(
            "capability_descriptors_are_explicit",
            all(bool(item.get("capabilities")) for item in manifest.get("providers", [])),
            str({item["backend_id"]: item["capabilities"] for item in manifest.get("providers", [])}),
        )
    )
    dry = catalog.preflight(action="mouse_click")
    scenarios.append(OutputBackendScenario("dry_run_preflight_ready", dry.ok and dry.eligible, dry.detail))
    scenarios.append(
        OutputBackendScenario(
            "preflight_never_dispatches",
            dry.preflight_only and not dry.execution_enabled and not dry.dispatcher_called and not dry.real_input_dispatched,
            str(dry.to_dict()),
        )
    )
    unknown_backend = catalog.preflight(backend_id="missing", action="mouse_click")
    scenarios.append(
        OutputBackendScenario(
            "unknown_backend_rejected",
            unknown_backend.error_code == "output_backend_not_registered",
            unknown_backend.error_code,
        )
    )
    unknown_action = catalog.preflight(action="launch_missiles")
    scenarios.append(
        OutputBackendScenario(
            "unknown_action_rejected",
            unknown_action.error_code == "output_action_unknown",
            unknown_action.error_code,
        )
    )
    real_disabled = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=False,
    )
    scenarios.append(
        OutputBackendScenario(
            "real_output_requires_explicit_enable",
            real_disabled.error_code == "output_real_input_not_enabled",
            real_disabled.error_code,
        )
    )
    missing_auth = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
    )
    scenarios.append(
        OutputBackendScenario(
            "real_output_requires_existing_authorization",
            missing_auth.error_code == "output_authorization_missing",
            missing_auth.error_code,
        )
    )
    bad_contract = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
        authorization=_authorization(contract="unknown_contract"),
    )
    scenarios.append(
        OutputBackendScenario(
            "unknown_authorization_contract_rejected",
            bad_contract.error_code == "output_authorization_contract_unknown",
            bad_contract.error_code,
        )
    )
    mismatch = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
        authorization=_authorization(backend="foreground_pyautogui"),
    )
    scenarios.append(
        OutputBackendScenario(
            "authorization_identity_mismatch_rejected",
            mismatch.error_code == "output_authorization_backend_mismatch",
            mismatch.error_code,
        )
    )
    rejected = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
        authorization=_authorization(granted=False),
    )
    scenarios.append(
        OutputBackendScenario(
            "rejected_authorization_stays_rejected",
            rejected.error_code == "output_authorization_rejected",
            rejected.error_code,
        )
    )
    authorized = catalog.preflight(
        backend_id="bound_foreground_pyautogui",
        action="mouse_click",
        real_input_enabled=True,
        authorization=_authorization(),
    )
    scenarios.append(
        OutputBackendScenario(
            "existing_authorization_accepted_preflight_only",
            authorized.ok and authorized.eligible and authorized.preflight_only and not authorized.execution_enabled,
            authorized.detail,
        )
    )
    plugin = build_builtin_output_provider_plugin(catalog)
    registry = BackendPluginRegistry([plugin])
    plugin_manifest = registry.manifest(include_probe=True)
    scenarios.append(
        OutputBackendScenario(
            "plugin_contract_exposes_per_backend_metadata",
            plugin_manifest.get("provider_count") == len(ids)
            and all(str(item.get("provider_id", "")).startswith("host.output.") for item in plugin_manifest.get("providers", [])),
            str(registry.provider_ids()),
        )
    )
    scenarios.append(
        OutputBackendScenario(
            "plugin_output_catalog_adds_no_dispatch",
            plugin_manifest.get("boundaries", {}).get("execution_dispatch_added") is False
            and plugin_manifest.get("boundaries", {}).get("runtime_plan_extension_enabled") is False,
            str(plugin_manifest.get("boundaries", {})),
        )
    )
    scenarios.append(
        OutputBackendScenario(
            "blueprint_runtime_runner_unchanged",
            manifest.get("boundaries", {}).get("blueprint_v2_changed") is False
            and manifest.get("boundaries", {}).get("runtime_plan_changed") is False
            and manifest.get("boundaries", {}).get("runner_semantics_changed") is False,
            str(manifest.get("boundaries", {})),
        )
    )
    scenarios.append(
        OutputBackendScenario(
            "real_backends_are_never_default",
            all(item.dry_run or item.backend_id != catalog.default_backend_id for item in (catalog.resolve(key) for key in ids) if item is not None),
            catalog.default_backend_id,
        )
    )
    ok = all(item.ok for item in scenarios)
    return OutputBackendAuditReport(
        ok=ok,
        scenarios=tuple(scenarios),
        catalog=manifest,
        plugin_registry=plugin_manifest,
    )


def validate_output_backend_expansion(report: OutputBackendAuditReport) -> list[str]:
    errors: list[str] = []
    if report.contract != OUTPUT_BACKEND_EXPANSION_CONTRACT:
        errors.append("output backend expansion contract mismatch")
    if report.schema_version != OUTPUT_BACKEND_AUDIT_SCHEMA:
        errors.append("output backend expansion audit schema mismatch")
    if not report.ok:
        errors.append("output backend expansion audit reported failure")
    failed = [item.name for item in report.scenarios if not item.ok]
    if failed:
        errors.append("failed scenarios: " + ", ".join(failed))
    if report.catalog.get("default_backend_id") != OUTPUT_BACKEND_DEFAULT:
        errors.append("dry_run default backend changed")
    boundaries = report.catalog.get("boundaries", {})
    for key in (
        "host_owned_only",
        "preflight_only",
        "dry_run_default_preserved",
        "existing_real_input_authorization_required",
    ):
        if boundaries.get(key) is not True:
            errors.append(f"catalog boundary missing: {key}")
    for key in (
        "dispatch_added",
        "plugin_auto_discovery",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_semantics_changed",
    ):
        if boundaries.get(key) is not False:
            errors.append(f"catalog boundary violated: {key}")
    return errors


def render_output_backend_expansion(report: OutputBackendAuditReport) -> str:
    lines = [
        "Automation Studio Output Backend Expansion Foundation v0.1",
        "========================================================",
        f"Schema: {report.schema_version}",
        f"Contract: {report.contract}",
        f"OK: {report.ok}",
        f"Providers: {report.catalog.get('provider_count', 0)}",
        f"Default: {report.catalog.get('default_backend_id', '')}",
        "",
        "Scenarios:",
    ]
    for item in report.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAIL'}] {item.name}: {item.detail}")
    lines.extend(
        [
            "",
            "Boundaries:",
            "  host_owned_only=True",
            "  preflight_only=True",
            "  dry_run_default_preserved=True",
            "  existing_real_input_authorization_required=True",
            "  execution_dispatch_added=False",
            "  plugin_auto_discovery=False",
            "  blueprint_v2_changed=False",
            "  runtime_plan_changed=False",
            "  runner_semantics_changed=False",
            "",
        ]
    )
    return "\n".join(lines)


def write_output_backend_expansion(
    report: OutputBackendAuditReport,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / "output_backend_expansion.json"
    text_path = root / "output_backend_expansion.txt"
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(render_output_backend_expansion(report), encoding="utf-8")
    return json_path, text_path
