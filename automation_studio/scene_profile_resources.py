from __future__ import annotations

"""Saved first-class SceneState profile resources.

These resources are authoring facts only.  The standard compiler resolves them
into the existing ``orchestrator.scene_state_source`` parameter contract before
RuntimePlan execution.  They do not add a second runtime, provider authority, or
Qt-side orchestration path.
"""

from dataclasses import dataclass
from typing import Any, Mapping, TYPE_CHECKING

from automation_studio.evidence_fusion import (
    EVIDENCE_FUSION_PROFILE_SCHEMA,
    EvidenceFusionProfile,
)
from automation_studio.evidence_resolution import (
    EVIDENCE_RESOLUTION_PROFILE_SCHEMA,
    EvidenceResolutionProfile,
)
from automation_studio.temporal_scene_state import (
    TEMPORAL_SCENE_STATE_PROFILE_SCHEMA,
    TemporalSceneStateProfile,
)
from automation_studio.scene_context_classifier import (
    SCENE_CONTEXT_CLASSIFIER_SCHEMA,
    DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE,
    SceneContextClassifierProfile,
)

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource


EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE = "evidence_resolution_profile"
EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE = "evidence_fusion_profile"
TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE = "temporal_scene_profile"
SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE = "scene_context_classifier_profile"

SCENE_PROFILE_RESOURCE_TYPES = frozenset(
    {
        EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
        EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
        TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE,
        SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
    }
)

SCENE_PROFILE_NOT_FOUND = "SCENE_PROFILE_NOT_FOUND"
SCENE_PROFILE_TYPE_MISMATCH = "SCENE_PROFILE_TYPE_MISMATCH"
SCENE_PROFILE_SCHEMA_INVALID = "SCENE_PROFILE_SCHEMA_INVALID"


class SceneProfileResourceError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


@dataclass(frozen=True)
class ResolvedSceneProfileResource:
    resource_id: str
    profile_id: str
    resource_type: str
    value: dict[str, Any]


def _identity_key(resource_type: str) -> str:
    if resource_type in {
        EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
        EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
        SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
    }:
        return "profile_id"
    return ""


def _project_resource_index(project: "BlueprintV2Project") -> dict[str, "BlueprintV2Resource"]:
    result: dict[str, "BlueprintV2Resource"] = {}
    for resource in project.resources:
        result[str(resource.id)] = resource
        identity_key = _identity_key(str(resource.resource_type))
        if not identity_key or not isinstance(resource.value, Mapping):
            continue
        identity = str(resource.value.get(identity_key, "") or "").strip()
        if identity:
            result.setdefault(identity, resource)
    return result


def parse_scene_profile_resource(resource: "BlueprintV2Resource") -> ResolvedSceneProfileResource:
    resource_type = str(resource.resource_type or "")
    if resource_type not in SCENE_PROFILE_RESOURCE_TYPES:
        raise SceneProfileResourceError(
            SCENE_PROFILE_TYPE_MISMATCH,
            f"resource {resource.id!r} is not a SceneState profile resource",
        )
    if not isinstance(resource.value, Mapping):
        raise SceneProfileResourceError(
            SCENE_PROFILE_SCHEMA_INVALID,
            f"resource {resource.id!r} value must be an object",
        )
    raw = dict(resource.value)
    try:
        if resource_type == EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE:
            profile = EvidenceResolutionProfile.from_dict(raw)
            value = profile.to_dict()
            profile_id = profile.profile_id
        elif resource_type == EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE:
            profile = EvidenceFusionProfile.from_dict(raw)
            value = profile.to_dict()
            profile_id = profile.profile_id
        elif resource_type == TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE:
            profile = TemporalSceneStateProfile.from_dict(raw)
            value = profile.to_dict()
            profile_id = str(resource.id)
        else:
            profile = SceneContextClassifierProfile.from_dict(raw)
            value = profile.to_dict()
            profile_id = profile.profile_id
    except (TypeError, ValueError) as exc:
        raise SceneProfileResourceError(
            SCENE_PROFILE_SCHEMA_INVALID,
            f"resource {resource.id!r}: {exc}",
        ) from exc
    return ResolvedSceneProfileResource(
        resource_id=str(resource.id),
        profile_id=str(profile_id),
        resource_type=resource_type,
        value=value,
    )


def resolve_scene_profile_resource(
    project: "BlueprintV2Project",
    profile_ref: str,
    *,
    expected_type: str,
) -> ResolvedSceneProfileResource:
    reference = str(profile_ref or "").strip()
    resource = _project_resource_index(project).get(reference)
    if resource is None:
        raise SceneProfileResourceError(
            SCENE_PROFILE_NOT_FOUND,
            f"profile resource {reference!r} was not found",
        )
    if str(resource.resource_type) != str(expected_type):
        raise SceneProfileResourceError(
            SCENE_PROFILE_TYPE_MISMATCH,
            f"profile resource {reference!r} must be {expected_type}, actual={resource.resource_type}",
        )
    return parse_scene_profile_resource(resource)


def validate_project_scene_profile_resources(project: "BlueprintV2Project") -> list[str]:
    errors: list[str] = []
    for resource in project.resources:
        if str(resource.resource_type) not in SCENE_PROFILE_RESOURCE_TYPES:
            continue
        try:
            parse_scene_profile_resource(resource)
        except SceneProfileResourceError as exc:
            errors.append(str(exc))

    node_refs = {
        "evidence_resolution_profile_id": EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE,
        "evidence_fusion_profile_id": EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE,
        "temporal_scene_profile_id": TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE,
        "scene_context_classifier_profile_id": SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE,
    }
    for node in project.nodes:
        if str(node.spec) != "orchestrator.scene_state_source":
            continue
        for param_name, expected_type in node_refs.items():
            profile_ref = str(dict(node.params or {}).get(param_name, "") or "").strip()
            if not profile_ref:
                continue
            try:
                resolve_scene_profile_resource(project, profile_ref, expected_type=expected_type)
            except SceneProfileResourceError as exc:
                errors.append(f"node {node.id}: {param_name}: {exc}")
    return errors


DEFAULT_EVIDENCE_RESOLUTION_PROFILE = {
    "schema_version": EVIDENCE_RESOLUTION_PROFILE_SCHEMA,
    "profile_id": "",
    "required_coordinate_space": "window_client",
    "max_evidence_age_ms": 1000,
    "minimum_confidence": 0.35,
    "low_confidence_status": "held",
    "required_scope": "perception",
    "required_source_type": "observer",
    "require_frame_match": True,
    "require_generation_match": True,
}

DEFAULT_EVIDENCE_FUSION_PROFILE = {
    "schema_version": EVIDENCE_FUSION_PROFILE_SCHEMA,
    "profile_id": "",
    "observer_id_priorities": {},
    "observer_type_priorities": {},
    "default_priority": 0,
    "position_merge_distance_px": 12.0,
    "position_conflict_mode": "held",
    "scalar_merge_tolerance": 0.02,
    "scalar_conflict_mode": "held",
    "presence_conflict_mode": "priority_winner",
}

DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE = dict(DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE)

DEFAULT_TEMPORAL_SCENE_PROFILE = {
    "schema_version": TEMPORAL_SCENE_STATE_PROFILE_SCHEMA,
    "enabled": False,
    "association_distance_px": 48.0,
    "replacement_distance_px": 160.0,
    "loss_tolerance_frames": 2,
    "max_retained_age_ms": 750,
    "allow_spatial_reassociation": True,
    "reset_on_source_identity_change": True,
    "selection_policy": "sticky_confidence_continuity",
}


__all__ = [
    "EVIDENCE_RESOLUTION_PROFILE_RESOURCE_TYPE",
    "EVIDENCE_FUSION_PROFILE_RESOURCE_TYPE",
    "TEMPORAL_SCENE_PROFILE_RESOURCE_TYPE",
    "SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE_TYPE",
    "SCENE_PROFILE_RESOURCE_TYPES",
    "SCENE_PROFILE_NOT_FOUND",
    "SCENE_PROFILE_TYPE_MISMATCH",
    "SCENE_PROFILE_SCHEMA_INVALID",
    "SceneProfileResourceError",
    "ResolvedSceneProfileResource",
    "parse_scene_profile_resource",
    "resolve_scene_profile_resource",
    "validate_project_scene_profile_resources",
    "DEFAULT_EVIDENCE_RESOLUTION_PROFILE",
    "DEFAULT_EVIDENCE_FUSION_PROFILE",
    "DEFAULT_TEMPORAL_SCENE_PROFILE",
    "DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE_RESOURCE",
]
