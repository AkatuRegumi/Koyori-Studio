from __future__ import annotations

"""Product-layer authoring projection for CaptureSource + CaptureTransport pairs.

This module is intentionally read-only.  It discovers valid resource pairings
using the same capture registries that the canonical compiler/runtime use, so
the Qt workbench does not maintain a second compatibility table or infer a
backend from a window binding.
"""

from dataclasses import asdict, dataclass
from typing import Any

from automation_studio.capture_source_registry import (
    CAPTURE_SOURCE_RESOURCE_TYPE,
    CAPTURE_SOURCE_SCHEMA,
    CaptureSourceResource,
)
from automation_studio.io_transport_resources import (
    CAPTURE_TRANSPORT_RESOURCE_TYPE,
    CaptureProviderRegistry,
    CaptureTransportResource,
)


SCENE_CAPTURE_AUTHORING_SCHEMA = "scene_capture_authoring_catalog_v0_1"
SCENE_CAPTURE_AUTHORING_CONTRACT = (
    "canonical_capture_source_transport_pairing_for_scene_state_authoring_"
    "registry_truth_no_backend_inference_no_runtime_authority_v0_1"
)


@dataclass(frozen=True)
class SceneCaptureAuthoringCandidate:
    capture_source_resource_id: str
    capture_transport_resource_id: str
    source_kind: str
    coordinate_space: str
    provider_id: str
    requires_window: bool
    target_role: str = ""
    legacy_window_binding_id: str = ""

    def label(self) -> str:
        target = ""
        if self.target_role:
            target = f" · target={self.target_role}"
        elif self.legacy_window_binding_id:
            target = f" · WindowBinding={self.legacy_window_binding_id}"
        return (
            f"{self.capture_source_resource_id}  →  "
            f"{self.capture_transport_resource_id} ({self.provider_id})"
            f" · {self.source_kind}/{self.coordinate_space}{target}"
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SceneCaptureAuthoringCatalog:
    candidates: tuple[SceneCaptureAuthoringCandidate, ...]
    rejected: tuple[dict[str, str], ...] = ()

    def for_seed_resource(self, resource_id: str) -> tuple[SceneCaptureAuthoringCandidate, ...]:
        seed = str(resource_id or "").strip()
        if not seed:
            return self.candidates
        return tuple(
            candidate
            for candidate in self.candidates
            if seed
            in {
                candidate.capture_source_resource_id,
                candidate.capture_transport_resource_id,
            }
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": SCENE_CAPTURE_AUTHORING_SCHEMA,
            "contract": SCENE_CAPTURE_AUTHORING_CONTRACT,
            "candidates": [item.to_dict() for item in self.candidates],
            "rejected": [dict(item) for item in self.rejected],
            "boundaries": {
                "mutates_blueprint": False,
                "selects_backend_automatically": False,
                "runtime_authority": False,
                "runner_authority": False,
                "provider_registry_is_compatibility_truth": True,
            },
        }


def build_scene_capture_authoring_catalog(
    project: Any,
    *,
    provider_registry: CaptureProviderRegistry | None = None,
) -> SceneCaptureAuthoringCatalog:
    registry = provider_registry or CaptureProviderRegistry.default()
    sources: list[CaptureSourceResource] = []
    transports: list[CaptureTransportResource] = []
    rejected: list[dict[str, str]] = []

    for resource in list(getattr(project, "resources", []) or []):
        resource_type = str(getattr(resource, "resource_type", "") or "")
        if resource_type == CAPTURE_SOURCE_RESOURCE_TYPE:
            raw = getattr(resource, "value", {})
            # Historical source_type/region_space capture records remain
            # compatibility-only and are not offered by the new product wizard.
            if not isinstance(raw, dict) or str(raw.get("schema", "") or "") != CAPTURE_SOURCE_SCHEMA:
                continue
            try:
                sources.append(CaptureSourceResource.from_blueprint_resource(resource))
            except Exception as exc:
                rejected.append(
                    {
                        "capture_source_resource_id": str(getattr(resource, "id", "") or ""),
                        "capture_transport_resource_id": "",
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
        elif resource_type == CAPTURE_TRANSPORT_RESOURCE_TYPE:
            try:
                transports.append(CaptureTransportResource.from_blueprint_resource(resource))
            except Exception as exc:
                rejected.append(
                    {
                        "capture_source_resource_id": "",
                        "capture_transport_resource_id": str(getattr(resource, "id", "") or ""),
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )

    candidates: list[SceneCaptureAuthoringCandidate] = []
    for source in sources:
        for transport in transports:
            try:
                descriptor = registry.preflight(
                    transport,
                    source_kind=source.source_kind,
                    coordinate_space=source.coordinate_space,
                )
            except Exception as exc:
                rejected.append(
                    {
                        "capture_source_resource_id": source.source_resource_id,
                        "capture_transport_resource_id": transport.source_resource_id,
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
                continue
            candidates.append(
                SceneCaptureAuthoringCandidate(
                    capture_source_resource_id=source.source_resource_id,
                    capture_transport_resource_id=transport.source_resource_id,
                    source_kind=source.source_kind,
                    coordinate_space=source.coordinate_space,
                    provider_id=transport.provider_id,
                    requires_window=bool(descriptor.requires_window),
                    target_role=source.target_role,
                    legacy_window_binding_id=source.window_binding_id,
                )
            )

    candidates.sort(
        key=lambda item: (
            item.capture_source_resource_id,
            item.capture_transport_resource_id,
            item.provider_id,
        )
    )
    return SceneCaptureAuthoringCatalog(
        candidates=tuple(candidates),
        rejected=tuple(rejected),
    )


__all__ = [
    "SCENE_CAPTURE_AUTHORING_CONTRACT",
    "SCENE_CAPTURE_AUTHORING_SCHEMA",
    "SceneCaptureAuthoringCandidate",
    "SceneCaptureAuthoringCatalog",
    "build_scene_capture_authoring_catalog",
]
