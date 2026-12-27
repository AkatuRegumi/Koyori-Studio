from __future__ import annotations

"""Typed read-only capture activity facts for Resident/active-task projection.

This module does not select capture providers and owns no capture, Runner,
RuntimePlan, input, shell, or lifecycle authority.  It classifies already-
materialized canonical capture facts so human-facing surfaces can distinguish
Resident cruise observation from the two native GPU active-capture scopes.
"""

from dataclasses import dataclass, field
from typing import Any, Mapping

from automation_studio.native_dxgi_gpu_surface import NATIVE_DXGI_GPU_PROVIDER_ID
from automation_studio.native_wgc_gpu_surface import NATIVE_WGC_GPU_PROVIDER_ID

CAPTURE_ACTIVITY_PROFILE_SCHEMA = "capture_activity_profile_v0_1"
CAPTURE_ACTIVITY_PROFILE_CONTRACT = (
    "read_only_classification_of_existing_capture_source_transport_and_materialized_"
    "backend_facts_no_provider_selection_no_fallback_no_runner_no_input_v0_1"
)

CAPTURE_PROFILE_NONE = "NONE"
CAPTURE_PROFILE_CRUISE = "CRUISE"
CAPTURE_PROFILE_ACTIVE_WINDOW = "ACTIVE_WINDOW"
CAPTURE_PROFILE_ACTIVE_DESKTOP = "ACTIVE_DESKTOP"
CAPTURE_PROFILE_OTHER = "OTHER"
CAPTURE_ACTIVITY_PROFILES = frozenset(
    {
        CAPTURE_PROFILE_NONE,
        CAPTURE_PROFILE_CRUISE,
        CAPTURE_PROFILE_ACTIVE_WINDOW,
        CAPTURE_PROFILE_ACTIVE_DESKTOP,
        CAPTURE_PROFILE_OTHER,
    }
)


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def capture_pixel_source(provider_id: str) -> str:
    """Describe registered backend semantics; never select or probe a provider."""
    if provider_id in {"wgc_window", NATIVE_WGC_GPU_PROVIDER_ID}:
        return "WINDOW_SURFACE"
    if provider_id in {"mss_window_client", "mss_virtual_desktop", NATIVE_DXGI_GPU_PROVIDER_ID}:
        return "SCREEN_COMPOSITE"
    return "UNKNOWN"


@dataclass(frozen=True)
class CaptureActivityFact:
    profile: str
    provider_id: str = ""
    source_kind: str = ""
    coordinate_space: str = ""
    capture_source_id: str = ""
    transport_id: str = ""
    fallback_policy: str = "none"
    runtime_materialized: bool = False
    resident_low_frequency: bool = False
    read_only: bool = True
    details: Mapping[str, Any] = field(default_factory=dict)
    schema: str = CAPTURE_ACTIVITY_PROFILE_SCHEMA
    contract: str = CAPTURE_ACTIVITY_PROFILE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "profile": str(self.profile),
            "provider_id": str(self.provider_id),
            "source_kind": str(self.source_kind),
            "coordinate_space": str(self.coordinate_space),
            "capture_source_id": str(self.capture_source_id),
            "transport_id": str(self.transport_id),
            "fallback_policy": str(self.fallback_policy),
            "runtime_materialized": bool(self.runtime_materialized),
            "resident_low_frequency": bool(self.resident_low_frequency),
            "read_only": bool(self.read_only),
            "details": dict(self.details or {}),
            "provider_selection_authority": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_generation_authority": False,
            "input_authority": False,
            "shell_authority": False,
        }


def classify_capture_activity(
    *,
    binding: Mapping[str, Any] | None,
    transport: Mapping[str, Any] | None,
    source: Mapping[str, Any] | None = None,
    resident_low_frequency: bool = False,
    runtime_materialized: bool = False,
) -> CaptureActivityFact:
    """Classify existing capture facts without selecting or mutating a backend.

    `CRUISE` is a Resident lifetime fact: any explicitly configured read-only
    low-frequency Resident observation session is cruise, regardless of which
    future explicit provider is chosen for that session.

    `ACTIVE_WINDOW` and `ACTIVE_DESKTOP` intentionally require the formal native
    GPU providers.  Python WGC/MSS remain valid capture products, but are
    classified as OTHER rather than silently masquerading as the R5D active
    native profiles.
    """

    binding_map = _mapping(binding)
    transport_map = _mapping(transport)
    source_map = _mapping(source)

    provider_id = _text(binding_map.get("provider_id") or transport_map.get("provider_id"))
    coordinate_space = _text(
        binding_map.get("coordinate_space") or source_map.get("coordinate_space")
    )
    source_kind = _text(
        source_map.get("source_kind")
        or _mapping(transport_map.get("settings")).get("source_kind")
    )
    capture_source_id = _text(
        source_map.get("source_id")
        or _mapping(transport_map.get("settings")).get("capture_source_id")
    )
    transport_id = _text(transport_map.get("transport_id"))
    fallback_policy = _text(transport_map.get("fallback_policy") or "none").lower() or "none"

    if resident_low_frequency:
        profile = CAPTURE_PROFILE_CRUISE
    elif provider_id == NATIVE_WGC_GPU_PROVIDER_ID and coordinate_space == "window_client":
        profile = CAPTURE_PROFILE_ACTIVE_WINDOW
    elif provider_id == NATIVE_DXGI_GPU_PROVIDER_ID and coordinate_space == "screen":
        profile = CAPTURE_PROFILE_ACTIVE_DESKTOP
    elif provider_id:
        profile = CAPTURE_PROFILE_OTHER
    else:
        profile = CAPTURE_PROFILE_NONE

    # Source kind is useful to surfaces but does not need to be duplicated in
    # transport settings.  Derive the canonical scope only when it is uniquely
    # implied by an already validated coordinate/provider fact.
    if not source_kind:
        if profile == CAPTURE_PROFILE_ACTIVE_WINDOW:
            source_kind = "window_client"
        elif profile in {CAPTURE_PROFILE_ACTIVE_DESKTOP, CAPTURE_PROFILE_CRUISE} and coordinate_space == "screen":
            source_kind = "virtual_desktop"

    return CaptureActivityFact(
        profile=profile,
        provider_id=provider_id,
        source_kind=source_kind,
        coordinate_space=coordinate_space,
        capture_source_id=capture_source_id,
        transport_id=transport_id,
        fallback_policy=fallback_policy,
        runtime_materialized=bool(runtime_materialized),
        resident_low_frequency=bool(resident_low_frequency),
        read_only=True,
        details={
            "automatic_backend_selection": False,
            "hidden_fallback": False,
        },
    )


__all__ = [
    "CAPTURE_ACTIVITY_PROFILE_SCHEMA",
    "CAPTURE_ACTIVITY_PROFILE_CONTRACT",
    "CAPTURE_PROFILE_NONE",
    "CAPTURE_PROFILE_CRUISE",
    "CAPTURE_PROFILE_ACTIVE_WINDOW",
    "CAPTURE_PROFILE_ACTIVE_DESKTOP",
    "CAPTURE_PROFILE_OTHER",
    "CAPTURE_ACTIVITY_PROFILES",
    "CaptureActivityFact",
    "classify_capture_activity",
]
