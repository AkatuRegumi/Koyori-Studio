from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
    from automation_studio.unified_perception import UnifiedPerceptionProfile

MODEL_RESOURCE_SCHEMA = "model_resource_metadata_v0_1"
MODEL_RESOURCE_TYPE = "model_resource"
OBSERVER_PROFILE_RESOURCE_TYPE = "observer_profile"

MODEL_RESOURCE_SCHEMA_INVALID = "MODEL_RESOURCE_SCHEMA_INVALID"
DUPLICATE_MODEL_RESOURCE_ID = "DUPLICATE_MODEL_RESOURCE_ID"
MODEL_RESOURCE_NOT_FOUND = "MODEL_RESOURCE_NOT_FOUND"
MODEL_RESOURCE_NOT_APPROVED = "MODEL_RESOURCE_NOT_APPROVED"
MODEL_ROLE_INCOMPATIBLE = "MODEL_ROLE_INCOMPATIBLE"
MODEL_SCOPE_INCOMPATIBLE = "MODEL_SCOPE_INCOMPATIBLE"
OBSERVER_PROFILE_NOT_FOUND = "OBSERVER_PROFILE_NOT_FOUND"

_APPROVAL_STATUSES = {"draft", "approved", "rejected", "deprecated"}
_APPROVAL_SOURCES = {"manual", "saved_explicit_metadata"}


class ModelResourceContractError(ValueError):
    """Structured metadata-only registry/observer-profile binding error."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


def _mapping(value: Any, *, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise ModelResourceContractError(
            MODEL_RESOURCE_SCHEMA_INVALID,
            f"{field_name} must be an object",
        )
    return {str(key): item for key, item in value.items()}


def _string_list(value: Any, *, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ModelResourceContractError(
            MODEL_RESOURCE_SCHEMA_INVALID,
            f"{field_name} must be a non-empty list",
        )
    result = tuple(str(item).strip() for item in value)
    if any(not item for item in result):
        raise ModelResourceContractError(
            MODEL_RESOURCE_SCHEMA_INVALID,
            f"{field_name} entries must be non-empty strings",
        )
    return result


def _scope_compatible(resource_scope: Mapping[str, Any], requested_scope: Mapping[str, Any]) -> bool:
    """A resource may be broader (`*`) but may not contradict requested scope."""

    for key, requested in requested_scope.items():
        if key not in resource_scope:
            return False
        available = resource_scope[key]
        if available == "*":
            continue
        if available != requested:
            return False
    return True


@dataclass(frozen=True)
class ModelResourceMetadata:
    model_resource_id: str
    model_role: str
    scope: dict[str, Any]
    approval_status: str
    resource_revision: str
    compatible_observer_types: tuple[str, ...]
    approval_source: str = ""
    artifact_descriptor: Any = None
    schema: str = MODEL_RESOURCE_SCHEMA
    source_resource_id: str = ""

    @classmethod
    def from_blueprint_resource(cls, resource: "BlueprintV2Resource") -> "ModelResourceMetadata":
        if resource.resource_type != MODEL_RESOURCE_TYPE:
            raise ModelResourceContractError(
                MODEL_RESOURCE_SCHEMA_INVALID,
                f"resource {resource.id!r} is not {MODEL_RESOURCE_TYPE}",
            )
        value = _mapping(resource.value, field_name=f"resource {resource.id}.value")
        schema = str(value.get("schema", "") or "")
        if schema != MODEL_RESOURCE_SCHEMA:
            raise ModelResourceContractError(
                MODEL_RESOURCE_SCHEMA_INVALID,
                f"resource {resource.id!r} schema must equal {MODEL_RESOURCE_SCHEMA!r}",
            )
        model_resource_id = str(value.get("model_resource_id", "") or "").strip()
        model_role = str(value.get("model_role", "") or "").strip()
        revision = str(value.get("resource_revision", "") or "").strip()
        approval_status = str(value.get("approval_status", "") or "").strip()
        approval_source = str(value.get("approval_source", "") or "").strip()
        if not model_resource_id:
            raise ModelResourceContractError(MODEL_RESOURCE_SCHEMA_INVALID, "model_resource_id is required")
        if not model_role:
            raise ModelResourceContractError(MODEL_RESOURCE_SCHEMA_INVALID, "model_role is required")
        if not revision:
            raise ModelResourceContractError(MODEL_RESOURCE_SCHEMA_INVALID, "resource_revision is required")
        if approval_status not in _APPROVAL_STATUSES:
            raise ModelResourceContractError(
                MODEL_RESOURCE_SCHEMA_INVALID,
                f"approval_status must be one of {sorted(_APPROVAL_STATUSES)}",
            )
        if approval_status == "approved" and approval_source not in _APPROVAL_SOURCES:
            raise ModelResourceContractError(
                MODEL_RESOURCE_SCHEMA_INVALID,
                "approved resources require explicit approval_source=manual|saved_explicit_metadata",
            )
        return cls(
            model_resource_id=model_resource_id,
            model_role=model_role,
            scope=_mapping(value.get("scope", {}), field_name="scope"),
            approval_status=approval_status,
            resource_revision=revision,
            compatible_observer_types=_string_list(
                value.get("compatible_observer_types"),
                field_name="compatible_observer_types",
            ),
            approval_source=approval_source,
            artifact_descriptor=value.get("artifact_descriptor"),
            schema=schema,
            source_resource_id=resource.id,
        )

    def compiled_binding(
        self,
        *,
        observer_profile_id: str,
        requested_model_role: str,
        requested_scope: Mapping[str, Any],
        observer_id: str = "",
    ) -> dict[str, Any]:
        payload = {
            "observer_profile_id": str(observer_profile_id),
            "model_resource_id": self.model_resource_id,
            "model_role": str(requested_model_role),
            "scope": dict(requested_scope),
            "approval_status": self.approval_status,
            "resource_revision": self.resource_revision,
        }
        if str(observer_id or ""):
            payload["observer_id"] = str(observer_id)
        return payload


@dataclass
class ModelResourceRegistry:
    """Metadata-only registry. It never opens artifacts or creates runtime objects."""

    _resources: dict[str, ModelResourceMetadata] = field(default_factory=dict)

    def register(self, metadata: ModelResourceMetadata) -> None:
        if metadata.model_resource_id in self._resources:
            raise ModelResourceContractError(
                DUPLICATE_MODEL_RESOURCE_ID,
                f"duplicate model_resource_id {metadata.model_resource_id!r}",
            )
        self._resources[metadata.model_resource_id] = metadata

    @classmethod
    def from_project(cls, project: "BlueprintV2Project") -> "ModelResourceRegistry":
        registry = cls()
        for resource in project.resources:
            if resource.resource_type == MODEL_RESOURCE_TYPE:
                registry.register(ModelResourceMetadata.from_blueprint_resource(resource))
        return registry

    def resolve(self, model_resource_id: str) -> ModelResourceMetadata:
        resource_id = str(model_resource_id or "")
        metadata = self._resources.get(resource_id)
        if metadata is None:
            raise ModelResourceContractError(
                MODEL_RESOURCE_NOT_FOUND,
                f"model_resource_id {resource_id!r} was not registered",
            )
        return metadata

    def resolve_approved_binding(
        self,
        *,
        observer_profile_id: str,
        model_binding: Mapping[str, Any],
        observer_types: set[str],
        profile_scope: Mapping[str, Any],
        observer_id: str = "",
    ) -> dict[str, Any]:
        model_resource_id = str(model_binding.get("model_resource_id", "") or "").strip()
        requested_role = str(model_binding.get("model_role", "") or "").strip()
        requested_scope = _mapping(
            model_binding.get("scope", profile_scope),
            field_name="observer_profile.model_binding.scope",
        )
        metadata = self.resolve(model_resource_id)
        if metadata.approval_status != "approved":
            raise ModelResourceContractError(
                MODEL_RESOURCE_NOT_APPROVED,
                f"model_resource_id {model_resource_id!r} approval_status={metadata.approval_status!r}",
            )
        if not requested_role or requested_role != metadata.model_role:
            raise ModelResourceContractError(
                MODEL_ROLE_INCOMPATIBLE,
                f"requested role {requested_role!r} does not match resource role {metadata.model_role!r}",
            )
        if observer_types and not observer_types.intersection(metadata.compatible_observer_types):
            raise ModelResourceContractError(
                MODEL_ROLE_INCOMPATIBLE,
                "observer profile types are incompatible with compatible_observer_types metadata",
            )
        if not _scope_compatible(metadata.scope, requested_scope):
            raise ModelResourceContractError(
                MODEL_SCOPE_INCOMPATIBLE,
                f"requested scope {requested_scope!r} is not compatible with resource scope {metadata.scope!r}",
            )
        return metadata.compiled_binding(
            observer_profile_id=observer_profile_id,
            requested_model_role=requested_role,
            requested_scope=requested_scope,
            observer_id=observer_id,
        )


def _parse_unified_perception_profile(payload: dict[str, Any]) -> "UnifiedPerceptionProfile":
    """Parse the existing profile family without making metadata registry import runtime-heavy modules.

    The import is deliberately deferred until validation/compilation is actually
    requested.  This keeps release-contract modules free to import CaptureBackendV2
    before Blueprint validator/compiler initialization without forming a cycle.
    """

    from automation_studio.unified_perception import UnifiedPerceptionProfile

    return UnifiedPerceptionProfile.from_dict(payload)


@dataclass(frozen=True)
class ResolvedObserverProfileResource:
    observer_profile_id: str
    profile: "UnifiedPerceptionProfile"
    compiled_model_binding: dict[str, Any]
    compiled_model_bindings: tuple[dict[str, Any], ...] = ()


def _observer_profile_resources(project: "BlueprintV2Project") -> dict[str, "BlueprintV2Resource"]:
    resources: dict[str, "BlueprintV2Resource"] = {}
    for resource in project.resources:
        if resource.resource_type != OBSERVER_PROFILE_RESOURCE_TYPE:
            continue
        profile_id = str(resource.value.get("profile_id", resource.id) or resource.id)
        resources[profile_id] = resource
        resources.setdefault(resource.id, resource)
    return resources


def resolve_observer_profile_resource(
    project: "BlueprintV2Project",
    observer_profile_id: str,
    *,
    registry: ModelResourceRegistry | None = None,
) -> ResolvedObserverProfileResource:
    profile_id = str(observer_profile_id or "").strip()
    resource = _observer_profile_resources(project).get(profile_id)
    if resource is None:
        raise ModelResourceContractError(
            OBSERVER_PROFILE_NOT_FOUND,
            f"observer_profile_id {profile_id!r} was not found",
        )
    profile_payload = dict(resource.value)
    profile_payload.setdefault("profile_id", profile_id)
    return compile_observer_profile(profile_payload, profile_id, registry or ModelResourceRegistry.from_project(project))


def require_declared_yolo_classes(artifact: Any, class_filter, *, observer_id: str) -> None:
    if not isinstance(artifact, Mapping) or artifact.get("kind") != "yolo_local_artifact_v0_1":
        return
    class_map = artifact.get("class_map")
    if not isinstance(class_map, Mapping) or not class_map:
        return
    try:
        ids = {int(item) for item in class_map}
        requested = {int(item) for item in class_filter}
    except (TypeError, ValueError):
        return  # Existing payload parsers own malformed values.
    missing = sorted(requested - ids)
    if missing:
        raise ModelResourceContractError("YOLO_STATIC_CLASS_NOT_DECLARED", f"{observer_id}: {missing}")


def compile_observer_profile(
    profile_payload: dict[str, Any], profile_id: str, registry: ModelResourceRegistry
) -> ResolvedObserverProfileResource:
    profile = _parse_unified_perception_profile(profile_payload)
    binding = dict(profile.model_binding or {})
    compiled_binding: dict[str, Any] = {}
    compiled_bindings: list[dict[str, Any]] = []
    if binding:
        compiled_binding = registry.resolve_approved_binding(
            observer_profile_id=profile_id,
            model_binding=binding,
            observer_types={item.observer_type for item in profile.observers},
            profile_scope=profile.scope,
        )
        artifact = registry.resolve(compiled_binding["model_resource_id"]).artifact_descriptor
        for observer in profile.observers:
            if observer.enabled and observer.observer_type == "yolo_detect":
                require_declared_yolo_classes(artifact, observer.params.get("class_filter", ()), observer_id=observer.observer_id)
    elif profile.model_bindings:
        observers_by_id = {item.observer_id: item for item in profile.observers}
        for item in profile.model_bindings:
            observer_id = str(item.get("observer_id", "") or "")
            observer = observers_by_id[observer_id]
            if observer.enabled and observer.observer_type == "yolo_detect":
                artifact = registry.resolve(item["model_resource_id"]).artifact_descriptor
                require_declared_yolo_classes(artifact, observer.params.get("class_filter", ()), observer_id=observer_id)
            compiled_bindings.append(
                registry.resolve_approved_binding(
                    observer_profile_id=profile_id,
                    model_binding=item,
                    observer_types={observer.observer_type},
                    profile_scope=profile.scope,
                    observer_id=observer_id,
                )
            )
    return ResolvedObserverProfileResource(
        observer_profile_id=profile_id,
        profile=profile,
        compiled_model_binding=compiled_binding,
        compiled_model_bindings=tuple(dict(item) for item in compiled_bindings),
    )


def validate_project_model_resource_bindings(project: "BlueprintV2Project") -> list[str]:
    errors: list[str] = []
    try:
        registry = ModelResourceRegistry.from_project(project)
    except ModelResourceContractError as exc:
        return [str(exc)]

    # Parse all saved ObserverProfile resources even when not currently referenced.
    for resource in project.resources:
        if resource.resource_type != OBSERVER_PROFILE_RESOURCE_TYPE:
            continue
        try:
            payload = dict(resource.value)
            payload.setdefault("profile_id", resource.id)
            _parse_unified_perception_profile(payload)
        except (TypeError, ValueError) as exc:
            errors.append(f"{MODEL_RESOURCE_SCHEMA_INVALID}: observer profile {resource.id!r}: {exc}")

    for node in project.nodes:
        if node.spec != "orchestrator.scene_state_source":
            continue
        profile_id = str(node.params.get("observer_profile_id", "") or "").strip()
        if not profile_id:
            continue
        try:
            resolve_observer_profile_resource(project, profile_id, registry=registry)
        except ModelResourceContractError as exc:
            errors.append(str(exc))
        except (TypeError, ValueError) as exc:
            errors.append(f"{MODEL_RESOURCE_SCHEMA_INVALID}: observer profile {profile_id!r}: {exc}")
    return errors


__all__ = [
    "MODEL_RESOURCE_SCHEMA",
    "MODEL_RESOURCE_TYPE",
    "OBSERVER_PROFILE_RESOURCE_TYPE",
    "MODEL_RESOURCE_SCHEMA_INVALID",
    "DUPLICATE_MODEL_RESOURCE_ID",
    "MODEL_RESOURCE_NOT_FOUND",
    "MODEL_RESOURCE_NOT_APPROVED",
    "MODEL_ROLE_INCOMPATIBLE",
    "MODEL_SCOPE_INCOMPATIBLE",
    "OBSERVER_PROFILE_NOT_FOUND",
    "ModelResourceContractError",
    "ModelResourceMetadata",
    "ModelResourceRegistry",
    "ResolvedObserverProfileResource",
    "resolve_observer_profile_resource",
    "validate_project_model_resource_bindings",
]
