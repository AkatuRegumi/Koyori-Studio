from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


ACTUATION_PROVIDER_CONTRACT_SCHEMA = "desktop_actuation_provider_contract_v0_1"
ACTUATION_AUTHORITY_DRY_RUN = "dry_run"
ACTUATION_AUTHORITY_FOREGROUND_PHYSICAL = "foreground_physical"
ACTUATION_AUTHORITY_TARGETED_OS = "targeted_os"
ACTUATION_AUTHORITY_EXTERNAL_NATIVE = "external_native"
ACTUATION_AUTHORITY_CLASSES = frozenset(
    {
        ACTUATION_AUTHORITY_DRY_RUN,
        ACTUATION_AUTHORITY_FOREGROUND_PHYSICAL,
        ACTUATION_AUTHORITY_TARGETED_OS,
        ACTUATION_AUTHORITY_EXTERNAL_NATIVE,
    }
)

ACTUATION_OWNERSHIP_NONE = "none"
ACTUATION_OWNERSHIP_PHYSICAL_HID = "physical_hid"
ACTUATION_OWNERSHIP_EXACT_WINDOW = "exact_window"
ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY = "external_capability"
ACTUATION_OWNERSHIP_DOMAINS = frozenset(
    {
        ACTUATION_OWNERSHIP_NONE,
        ACTUATION_OWNERSHIP_PHYSICAL_HID,
        ACTUATION_OWNERSHIP_EXACT_WINDOW,
        ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY,
    }
)

ACTUATION_TARGET_NONE = "none"
ACTUATION_TARGET_FOREGROUND_DESKTOP = "foreground_desktop"
ACTUATION_TARGET_EXACT_WINDOW = "exact_window"
ACTUATION_TARGET_EXTERNAL_CAPABILITY = "external_capability"
ACTUATION_TARGET_SCOPES = frozenset(
    {
        ACTUATION_TARGET_NONE,
        ACTUATION_TARGET_FOREGROUND_DESKTOP,
        ACTUATION_TARGET_EXACT_WINDOW,
        ACTUATION_TARGET_EXTERNAL_CAPABILITY,
    }
)


class ActuationAuthorityContractError(ValueError):
    pass


@dataclass(frozen=True)
class ActuationProviderContract:
    backend_id: str
    authority_class: str
    ownership_domain: str
    target_scope: str
    dry_run: bool
    real_output: bool
    background: bool
    requires_foreground: bool
    cursor_seized: bool
    requires_admin: bool
    supports_window_handle: bool
    capabilities: tuple[str, ...]
    execution_owner: str = "InputService"
    fallback_policy: str = "none"
    schema: str = ACTUATION_PROVIDER_CONTRACT_SCHEMA

    def validate(self) -> None:
        if not self.backend_id:
            raise ActuationAuthorityContractError("actuation backend_id is required")
        if self.authority_class not in ACTUATION_AUTHORITY_CLASSES:
            raise ActuationAuthorityContractError(
                f"unsupported actuation authority_class: {self.authority_class!r}"
            )
        if self.ownership_domain not in ACTUATION_OWNERSHIP_DOMAINS:
            raise ActuationAuthorityContractError(
                f"unsupported actuation ownership_domain: {self.ownership_domain!r}"
            )
        if self.target_scope not in ACTUATION_TARGET_SCOPES:
            raise ActuationAuthorityContractError(
                f"unsupported actuation target_scope: {self.target_scope!r}"
            )
        if self.fallback_policy != "none":
            raise ActuationAuthorityContractError("actuation provider fallback_policy must be 'none'")

        if self.authority_class == ACTUATION_AUTHORITY_DRY_RUN:
            if not self.dry_run or self.real_output:
                raise ActuationAuthorityContractError("dry-run authority cannot claim real output")
            if self.ownership_domain != ACTUATION_OWNERSHIP_NONE:
                raise ActuationAuthorityContractError("dry-run authority must not own a real actuation domain")
        elif self.authority_class == ACTUATION_AUTHORITY_FOREGROUND_PHYSICAL:
            if self.dry_run or not self.real_output:
                raise ActuationAuthorityContractError("foreground physical authority must be real output")
            if self.ownership_domain != ACTUATION_OWNERSHIP_PHYSICAL_HID:
                raise ActuationAuthorityContractError("foreground physical authority must use physical_hid ownership")
            if not self.requires_foreground or self.background:
                raise ActuationAuthorityContractError(
                    "foreground physical authority must require foreground and cannot claim background output"
                )
        elif self.authority_class == ACTUATION_AUTHORITY_TARGETED_OS:
            if self.dry_run or not self.real_output:
                raise ActuationAuthorityContractError("targeted OS authority must be real output")
            if self.ownership_domain != ACTUATION_OWNERSHIP_EXACT_WINDOW:
                raise ActuationAuthorityContractError("targeted OS authority must use exact_window ownership")
            if self.target_scope != ACTUATION_TARGET_EXACT_WINDOW or not self.supports_window_handle:
                raise ActuationAuthorityContractError(
                    "targeted OS authority requires exact-window targeting and window-handle capability"
                )
            if self.requires_foreground:
                raise ActuationAuthorityContractError("targeted OS authority must not require foreground")
            if not self.background or self.cursor_seized:
                raise ActuationAuthorityContractError(
                    "targeted OS authority must be background and must not seize the physical cursor"
                )
        elif self.authority_class == ACTUATION_AUTHORITY_EXTERNAL_NATIVE:
            if self.dry_run or not self.real_output:
                raise ActuationAuthorityContractError("external native authority must be real output")
            if self.ownership_domain != ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY:
                raise ActuationAuthorityContractError(
                    "external native authority must use external_capability ownership"
                )
            if self.target_scope != ACTUATION_TARGET_EXTERNAL_CAPABILITY:
                raise ActuationAuthorityContractError(
                    "external native authority must use external_capability target scope"
                )
            if self.requires_foreground:
                raise ActuationAuthorityContractError("external native authority must not require foreground")

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["capabilities"] = list(self.capabilities)
        return payload


def _capabilities_from_spec(spec: Mapping[str, Any]) -> tuple[str, ...]:
    fields = (
        ("supports_mouse", "mouse"),
        ("supports_keyboard", "keyboard"),
        ("supports_drag", "drag"),
        ("supports_scroll", "scroll"),
        ("supports_text", "text"),
        ("supports_hotkey", "hotkey"),
        ("supports_window_handle", "window_handle"),
    )
    return tuple(capability for field, capability in fields if bool(spec.get(field, False)))


def _legacy_authority_defaults(spec: Mapping[str, Any]) -> tuple[str, str, str]:
    """Map pre-DA1 InputService specs into the explicit authority taxonomy.

    Current product backends are all known foreground-physical or dry-run
    providers. Future background/native providers must publish the explicit
    fields instead of relying on this compatibility inference.
    """

    dry_run = bool(spec.get("dry_run", True))
    if dry_run:
        return (
            ACTUATION_AUTHORITY_DRY_RUN,
            ACTUATION_OWNERSHIP_NONE,
            ACTUATION_TARGET_NONE,
        )
    if bool(spec.get("requires_foreground", False)):
        return (
            ACTUATION_AUTHORITY_FOREGROUND_PHYSICAL,
            ACTUATION_OWNERSHIP_PHYSICAL_HID,
            (
                ACTUATION_TARGET_EXACT_WINDOW
                if bool(spec.get("supports_window_handle", False))
                else ACTUATION_TARGET_FOREGROUND_DESKTOP
            ),
        )
    raise ActuationAuthorityContractError(
        "real output backend must publish explicit DA1 actuation authority metadata"
    )


def provider_contract_from_backend_spec(spec: Mapping[str, Any]) -> ActuationProviderContract:
    data = dict(spec or {})
    backend_id = str(data.get("backend_id", "") or "").strip()
    explicit_authority = str(data.get("actuation_authority_class", "") or "").strip().lower()
    explicit_ownership = str(data.get("actuation_ownership_domain", "") or "").strip().lower()
    explicit_target = str(data.get("actuation_target_scope", "") or "").strip().lower()

    if any((explicit_authority, explicit_ownership, explicit_target)):
        if not all((explicit_authority, explicit_ownership, explicit_target)):
            raise ActuationAuthorityContractError(
                "actuation authority metadata must publish authority_class, ownership_domain and target_scope together"
            )
        authority_class, ownership_domain, target_scope = (
            explicit_authority,
            explicit_ownership,
            explicit_target,
        )
    else:
        authority_class, ownership_domain, target_scope = _legacy_authority_defaults(data)

    dry_run = bool(data.get("dry_run", True))
    contract = ActuationProviderContract(
        backend_id=backend_id,
        authority_class=authority_class,
        ownership_domain=ownership_domain,
        target_scope=target_scope,
        dry_run=dry_run,
        real_output=not dry_run,
        background=bool(data.get("background", False)),
        requires_foreground=bool(data.get("requires_foreground", False)),
        cursor_seized=bool(data.get("cursor_seized", False)),
        requires_admin=bool(data.get("requires_admin", False)),
        supports_window_handle=bool(data.get("supports_window_handle", False)),
        capabilities=_capabilities_from_spec(data),
    )
    contract.validate()
    return contract


__all__ = [
    "ACTUATION_PROVIDER_CONTRACT_SCHEMA",
    "ACTUATION_AUTHORITY_DRY_RUN",
    "ACTUATION_AUTHORITY_FOREGROUND_PHYSICAL",
    "ACTUATION_AUTHORITY_TARGETED_OS",
    "ACTUATION_AUTHORITY_EXTERNAL_NATIVE",
    "ACTUATION_OWNERSHIP_NONE",
    "ACTUATION_OWNERSHIP_PHYSICAL_HID",
    "ACTUATION_OWNERSHIP_EXACT_WINDOW",
    "ACTUATION_OWNERSHIP_EXTERNAL_CAPABILITY",
    "ACTUATION_TARGET_NONE",
    "ACTUATION_TARGET_FOREGROUND_DESKTOP",
    "ACTUATION_TARGET_EXACT_WINDOW",
    "ACTUATION_TARGET_EXTERNAL_CAPABILITY",
    "ActuationAuthorityContractError",
    "ActuationProviderContract",
    "provider_contract_from_backend_spec",
]
