from __future__ import annotations

"""Canonical Observation authoring-layer composition.

Observation layers are product-owned authoring assets that add generic,
non-model-backed observers to one stable Saved Blueprint v2 Observation without
rewriting that base document.  Composition happens before the existing standard
Blueprint v2 compiler, and the base Saved Blueprint path remains the runtime
model/artifact/admission authority.

This module owns no Capture, inference, Runner, Input, model approval/binding,
or runtime-model-admission authority.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.io_transport_resources import bound_project_resource
from automation_studio.model_resource_registry import (
    OBSERVER_PROFILE_RESOURCE_TYPE,
    ModelResourceRegistry,
    resolve_observer_profile_resource,
)
from automation_studio.unified_perception import (
    DeclarativeObserverProfile,
    RGB_PATCH_TEMPLATE_OBSERVER,
    RGB_REGION_COVERAGE_OBSERVER,
    UnifiedPerceptionProfile,
)


OBSERVATION_LAYER_SCHEMA = "observation_authoring_layer_v0_1"
OBSERVATION_LAYER_CONTRACT = (
    "stable_base_observation_plus_typed_non_model_observer_layers_canonical_precompile_"
    "composition_base_sha_and_model_authority_unchanged_no_capture_no_runner_no_input_v0_1"
)
SUPPORTED_OBSERVATION_LAYER_OBSERVER_TYPES = frozenset(
    {
        RGB_REGION_COVERAGE_OBSERVER,
        RGB_PATCH_TEMPLATE_OBSERVER,
    }
)
_FORBIDDEN_LAYER_KEYS = frozenset(
    {
        "model_binding",
        "model_bindings",
        "model_resource_id",
        "artifact_descriptor",
        "approval_status",
        "approval_source",
    }
)


class ObservationLayerCompositionError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_path(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalized_sha256(value: Any, *, code: str) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        text = text.split(":", 1)[1]
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise ObservationLayerCompositionError(code)
    return text


def _contains_forbidden_layer_key(value: Any, *, path: str = "$") -> str:
    if isinstance(value, Mapping):
        for raw_key, item in value.items():
            key = str(raw_key)
            if key in _FORBIDDEN_LAYER_KEYS:
                return f"{path}.{key}"
            found = _contains_forbidden_layer_key(item, path=f"{path}.{key}")
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found = _contains_forbidden_layer_key(item, path=f"{path}[{index}]")
            if found:
                return found
    return ""


@dataclass(frozen=True)
class ObservationAuthoringLayer:
    layer_id: str
    layer_revision: str
    base_observation_sha256: str
    target_observer_profile_id: str
    coordinate_space: str
    observers: tuple[dict[str, Any], ...]
    enabled: bool = True

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ObservationAuthoringLayer":
        if not isinstance(payload, Mapping):
            raise ObservationLayerCompositionError("OBSERVATION_LAYER_OBJECT_REQUIRED")
        data = dict(payload)
        allowed = {
            "schema",
            "contract",
            "layer_id",
            "layer_revision",
            "base_observation_sha256",
            "target_observer_profile_id",
            "coordinate_space",
            "observers",
            "enabled",
        }
        extra = sorted(set(data) - allowed)
        if extra:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        if str(data.get("schema", "") or "") != OBSERVATION_LAYER_SCHEMA:
            raise ObservationLayerCompositionError("OBSERVATION_LAYER_SCHEMA_INVALID")
        if str(data.get("contract", "") or "") != OBSERVATION_LAYER_CONTRACT:
            raise ObservationLayerCompositionError("OBSERVATION_LAYER_CONTRACT_INVALID")

        layer_id = str(data.get("layer_id", "") or "").strip()
        revision = str(data.get("layer_revision", "") or "").strip()
        profile_id = str(data.get("target_observer_profile_id", "") or "").strip()
        coordinate_space = str(data.get("coordinate_space", "") or "").strip()
        if not layer_id:
            raise ObservationLayerCompositionError("OBSERVATION_LAYER_ID_REQUIRED")
        if not revision:
            raise ObservationLayerCompositionError("OBSERVATION_LAYER_REVISION_REQUIRED")
        if not profile_id:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_TARGET_PROFILE_REQUIRED"
            )
        if not coordinate_space:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_COORDINATE_SPACE_REQUIRED"
            )

        base_sha = _normalized_sha256(
            data.get("base_observation_sha256"),
            code="OBSERVATION_LAYER_BASE_SHA256_INVALID",
        )
        raw_observers = data.get("observers", [])
        if not isinstance(raw_observers, list) or not raw_observers:
            raise ObservationLayerCompositionError("OBSERVATION_LAYER_OBSERVERS_REQUIRED")
        if len(raw_observers) > 128:
            raise ObservationLayerCompositionError("OBSERVATION_LAYER_OBSERVER_LIMIT")

        normalized: list[dict[str, Any]] = []
        observer_ids: list[str] = []
        for raw in raw_observers:
            if not isinstance(raw, Mapping):
                raise ObservationLayerCompositionError(
                    "OBSERVATION_LAYER_OBSERVER_OBJECT_REQUIRED"
                )
            forbidden_path = _contains_forbidden_layer_key(raw)
            if forbidden_path:
                raise ObservationLayerCompositionError(
                    "OBSERVATION_LAYER_MODEL_AUTHORITY_FORBIDDEN:" + forbidden_path
                )
            parsed = DeclarativeObserverProfile.from_dict(dict(raw))
            if parsed.observer_type not in SUPPORTED_OBSERVATION_LAYER_OBSERVER_TYPES:
                raise ObservationLayerCompositionError(
                    "OBSERVATION_LAYER_OBSERVER_TYPE_UNSUPPORTED:"
                    + str(parsed.observer_type)
                )
            observer_ids.append(parsed.observer_id)
            normalized.append(parsed.to_dict())
        if any(not item for item in observer_ids) or len(set(observer_ids)) != len(observer_ids):
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_OBSERVER_ID_DUPLICATE"
            )

        return cls(
            layer_id=layer_id,
            layer_revision=revision,
            base_observation_sha256=base_sha,
            target_observer_profile_id=profile_id,
            coordinate_space=coordinate_space,
            observers=tuple(normalized),
            enabled=bool(data.get("enabled", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": OBSERVATION_LAYER_SCHEMA,
            "contract": OBSERVATION_LAYER_CONTRACT,
            "layer_id": self.layer_id,
            "layer_revision": self.layer_revision,
            "base_observation_sha256": "sha256:" + self.base_observation_sha256,
            "target_observer_profile_id": self.target_observer_profile_id,
            "coordinate_space": self.coordinate_space,
            "observers": [deepcopy(item) for item in self.observers],
            "enabled": bool(self.enabled),
        }


def load_observation_authoring_layer(
    path: str | Path,
) -> ObservationAuthoringLayer:
    source = Path(path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise ObservationLayerCompositionError("OBSERVATION_LAYER_FILE_MISSING")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_JSON_INVALID"
        ) from exc
    return ObservationAuthoringLayer.from_dict(payload)


def save_observation_authoring_layer(
    layer: ObservationAuthoringLayer | Mapping[str, Any],
    path: str | Path,
) -> Path:
    normalized = (
        layer
        if isinstance(layer, ObservationAuthoringLayer)
        else ObservationAuthoringLayer.from_dict(layer)
    )
    target = Path(path).expanduser().resolve(strict=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(normalized.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def inspect_observation_layer_base(
    source_blueprint_path: str | Path,
) -> dict[str, Any]:
    """Resolve the canonical ObserverProfile target for one stable Base Observation."""

    source = Path(source_blueprint_path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_BASE_BLUEPRINT_MISSING"
        )
    project = __import__(
        "automation_studio.blueprint_v2.serializer",
        fromlist=["load_blueprint_v2"],
    ).load_blueprint_v2(source)
    scene_nodes = [
        node
        for node in project.nodes
        if bool(node.enabled)
        and str(node.spec or "") == "orchestrator.scene_state_source"
    ]
    if len(scene_nodes) != 1:
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_REQUIRES_EXACTLY_ONE_SCENE_STATE_SOURCE"
        )
    scene = scene_nodes[0]
    profile_resource = bound_project_resource(
        project,
        node_id=scene.id,
        port_name="observer_profile",
        expected_resource_type=OBSERVER_PROFILE_RESOURCE_TYPE,
    )
    binding_mode = "resource_edge"
    if profile_resource is None:
        profile_ref = str(
            dict(getattr(scene, "params", {}) or {}).get("observer_profile_id", "")
            or ""
        ).strip()
        if not profile_ref:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_BASE_OBSERVER_PROFILE_REQUIRED"
            )
        try:
            resolved = resolve_observer_profile_resource(
                project,
                profile_ref,
                registry=ModelResourceRegistry.from_project(project),
            )
        except Exception as exc:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_BASE_OBSERVER_PROFILE_UNRESOLVED:"
                + profile_ref
            ) from exc
        candidates = [
            resource
            for resource in project.resources
            if str(getattr(resource, "resource_type", "") or "")
            == OBSERVER_PROFILE_RESOURCE_TYPE
            and (
                str(getattr(resource, "id", "") or "") == profile_ref
                or str(
                    dict(getattr(resource, "value", {}) or {}).get(
                        "profile_id", ""
                    )
                    or ""
                )
                == resolved.observer_profile_id
            )
        ]
        unique = {
            str(getattr(resource, "id", "") or ""): resource
            for resource in candidates
        }
        if len(unique) != 1:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_BASE_OBSERVER_PROFILE_AMBIGUOUS:"
                + profile_ref
            )
        profile_resource = next(iter(unique.values()))
        binding_mode = "scene_param"

    profile_value = dict(profile_resource.value or {})
    profile_id = str(
        profile_value.get("profile_id", "") or profile_resource.id
    ).strip()
    coordinate_space = str(
        profile_value.get("coordinate_space", "") or ""
    ).strip()
    if not profile_id:
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_BASE_PROFILE_ID_REQUIRED"
        )
    if not coordinate_space:
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_BASE_COORDINATE_SPACE_REQUIRED"
        )
    # Canonical parser validates the base profile semantics before layers target it.
    UnifiedPerceptionProfile.from_dict(deepcopy(profile_value))
    return {
        "source_blueprint_path": source.as_posix(),
        "base_observation_sha256": "sha256:" + _sha256_path(source),
        "scene_state_source_node_id": str(scene.id),
        "observer_profile_resource_id": str(profile_resource.id),
        "observer_profile_id": profile_id,
        "coordinate_space": coordinate_space,
        "binding_mode": binding_mode,
        "base_blueprint_mutated": False,
        "model_authority_mutated": False,
    }


def compose_observation_authoring_layers(
    base_project: BlueprintV2Project,
    *,
    source_blueprint_path: str | Path,
    layer_paths: Sequence[str | Path],
) -> tuple[BlueprintV2Project, dict[str, Any]]:
    """Compose typed observer layers into an in-memory copy of one base Blueprint.

    The base Saved Blueprint bytes are never written.  ModelResource records and
    model-binding payloads are not writable by layers, and the returned project is
    compiled by the normal Blueprint v2 compiler using the *base* source path.
    """

    source = Path(source_blueprint_path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_BASE_BLUEPRINT_MISSING"
        )
    base_sha = _sha256_path(source)
    normalized_paths = tuple(
        Path(item).expanduser().resolve(strict=False) for item in layer_paths
    )
    if not normalized_paths:
        return deepcopy(base_project), {
            "schema": OBSERVATION_LAYER_SCHEMA,
            "contract": OBSERVATION_LAYER_CONTRACT,
            "active": False,
            "base_observation_path": source.as_posix(),
            "base_observation_sha256": "sha256:" + base_sha,
            "layer_count": 0,
            "observer_added_count": 0,
            "base_blueprint_mutated": False,
            "model_authority_mutated": False,
        }

    layers = [load_observation_authoring_layer(path) for path in normalized_paths]
    enabled_layers = [item for item in layers if item.enabled]
    layer_ids = [item.layer_id for item in enabled_layers]
    if len(layer_ids) != len(set(layer_ids)):
        raise ObservationLayerCompositionError("OBSERVATION_LAYER_ID_DUPLICATE")

    effective = type(base_project).from_dict(deepcopy(base_project.to_dict()))
    scene_nodes = [
        node
        for node in effective.nodes
        if bool(node.enabled) and str(node.spec or "") == "orchestrator.scene_state_source"
    ]
    if len(scene_nodes) != 1:
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_REQUIRES_EXACTLY_ONE_SCENE_STATE_SOURCE"
        )
    scene = scene_nodes[0]
    profile_resource = bound_project_resource(
        effective,
        node_id=scene.id,
        port_name="observer_profile",
        expected_resource_type=OBSERVER_PROFILE_RESOURCE_TYPE,
    )
    if profile_resource is None:
        # The standard compiler already supports the older, still-canonical
        # SceneState params.observer_profile_id binding when no first-class
        # resource edge is present. Layer composition must resolve the same base
        # authority instead of requiring a newer authoring representation.
        profile_ref = str(
            dict(getattr(scene, "params", {}) or {}).get("observer_profile_id", "")
            or ""
        ).strip()
        if profile_ref:
            try:
                resolved = resolve_observer_profile_resource(
                    effective,
                    profile_ref,
                    registry=ModelResourceRegistry.from_project(effective),
                )
            except Exception as exc:
                raise ObservationLayerCompositionError(
                    "OBSERVATION_LAYER_BASE_OBSERVER_PROFILE_UNRESOLVED:"
                    + profile_ref
                ) from exc
            candidates = [
                resource
                for resource in effective.resources
                if str(getattr(resource, "resource_type", "") or "")
                == OBSERVER_PROFILE_RESOURCE_TYPE
                and (
                    str(getattr(resource, "id", "") or "") == profile_ref
                    or str(
                        dict(getattr(resource, "value", {}) or {}).get(
                            "profile_id", ""
                        )
                        or ""
                    )
                    == resolved.observer_profile_id
                )
            ]
            unique = {
                str(getattr(resource, "id", "") or ""): resource
                for resource in candidates
            }
            if len(unique) == 1:
                profile_resource = next(iter(unique.values()))
            elif len(unique) > 1:
                raise ObservationLayerCompositionError(
                    "OBSERVATION_LAYER_BASE_OBSERVER_PROFILE_AMBIGUOUS:"
                    + profile_ref
                )
        if profile_resource is None:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_BASE_OBSERVER_PROFILE_REQUIRED"
            )
    profile_value = deepcopy(dict(profile_resource.value or {}))
    profile_id = str(
        profile_value.get("profile_id", "") or profile_resource.id
    ).strip()
    coordinate_space = str(profile_value.get("coordinate_space", "") or "").strip()

    base_observers_raw = list(profile_value.get("observers", []) or [])
    if any(not isinstance(item, Mapping) for item in base_observers_raw):
        raise ObservationLayerCompositionError(
            "OBSERVATION_LAYER_BASE_OBSERVER_LIST_INVALID"
        )
    base_observers = [deepcopy(dict(item)) for item in base_observers_raw]
    base_by_id = {
        str(item.get("observer_id", "") or "").strip(): deepcopy(dict(item))
        for item in base_observers
        if str(item.get("observer_id", "") or "").strip()
    }
    base_ids = set(base_by_id)
    layer_observer_ids: set[str] = set()
    shadowed_base_observer_ids: set[str] = set()
    added: list[dict[str, Any]] = []
    layer_facts: list[dict[str, Any]] = []

    for path, layer in zip(normalized_paths, layers):
        if not layer.enabled:
            layer_facts.append(
                {
                    "layer_id": layer.layer_id,
                    "layer_revision": layer.layer_revision,
                    "path": path.as_posix(),
                    "enabled": False,
                    "observer_count": 0,
                }
            )
            continue
        if layer.base_observation_sha256 != base_sha:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_BASE_SHA256_MISMATCH:"
                + layer.layer_id
            )
        if layer.target_observer_profile_id not in {
            str(profile_resource.id),
            profile_id,
        }:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_TARGET_PROFILE_MISMATCH:"
                + layer.layer_id
            )
        if layer.coordinate_space != coordinate_space:
            raise ObservationLayerCompositionError(
                "OBSERVATION_LAYER_COORDINATE_SPACE_MISMATCH:"
                + layer.layer_id
            )
        for observer in layer.observers:
            observer_id = str(observer.get("observer_id", "") or "").strip()
            if observer_id in base_ids:
                base_observer = base_by_id[observer_id]
                base_parsed = DeclarativeObserverProfile.from_dict(
                    deepcopy(base_observer)
                )
                layer_parsed = DeclarativeObserverProfile.from_dict(
                    deepcopy(observer)
                )
                compatible_shadow = bool(
                    base_parsed.observer_type
                    in SUPPORTED_OBSERVATION_LAYER_OBSERVER_TYPES
                    and base_parsed.observer_type == layer_parsed.observer_type
                    and base_parsed.to_dict().get("output")
                    == layer_parsed.to_dict().get("output")
                )
                if not compatible_shadow:
                    raise ObservationLayerCompositionError(
                        "OBSERVATION_LAYER_BASE_OBSERVER_ID_CONFLICT:" + observer_id
                    )
                # Compatibility/migration seam for pre-OL2 derived Observations:
                # a typed Layer may shadow the exact same supported non-model
                # observer/output identity in-memory. The Saved Base bytes stay
                # untouched, and model-backed/other observer collisions remain
                # fail-closed.
                shadowed_base_observer_ids.add(observer_id)
            if observer_id in layer_observer_ids:
                raise ObservationLayerCompositionError(
                    "OBSERVATION_LAYER_STACK_OBSERVER_ID_CONFLICT:" + observer_id
                )
            layer_observer_ids.add(observer_id)
            added.append(deepcopy(observer))
        layer_facts.append(
            {
                "layer_id": layer.layer_id,
                "layer_revision": layer.layer_revision,
                "path": path.as_posix(),
                "sha256": "sha256:" + _sha256_path(path),
                "enabled": True,
                "observer_count": len(layer.observers),
            }
        )

    effective_value = deepcopy(profile_value)
    effective_value["observation_mode"] = "observer_scene"
    effective_value["observers"] = [
        item
        for item in base_observers
        if str(item.get("observer_id", "") or "").strip()
        not in shadowed_base_observer_ids
    ] + added
    # Reuse the canonical UnifiedPerception parser as the semantic validator,
    # but preserve the original mapping so unknown future non-layer fields are
    # not silently discarded by this composition seam.
    UnifiedPerceptionProfile.from_dict(deepcopy(effective_value))
    profile_resource.value = effective_value

    effective.meta = dict(effective.meta or {})
    effective.meta["observation_layer_composition"] = {
        "schema": OBSERVATION_LAYER_SCHEMA,
        "contract": OBSERVATION_LAYER_CONTRACT,
        "active": True,
        "base_observation_path": source.as_posix(),
        "base_observation_sha256": "sha256:" + base_sha,
        "target_observer_profile_id": str(profile_resource.id),
        "effective_profile_id": profile_id,
        "coordinate_space": coordinate_space,
        "layer_count": len(enabled_layers),
        "observer_added_count": len(added),
        "base_observer_count": len(base_observers),
        "base_observer_shadowed_count": len(shadowed_base_observer_ids),
        "base_observer_shadowed_ids": sorted(shadowed_base_observer_ids),
        "effective_observer_count": (
            len(base_observers) - len(shadowed_base_observer_ids) + len(added)
        ),
        "layers": layer_facts,
        "base_blueprint_mutated": False,
        "model_authority_mutated": False,
        "capture_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "model_binding_authority": False,
        "runtime_model_admission_authority": False,
    }
    return effective, deepcopy(effective.meta["observation_layer_composition"])


__all__ = [
    "OBSERVATION_LAYER_SCHEMA",
    "OBSERVATION_LAYER_CONTRACT",
    "SUPPORTED_OBSERVATION_LAYER_OBSERVER_TYPES",
    "ObservationAuthoringLayer",
    "ObservationLayerCompositionError",
    "compose_observation_authoring_layers",
    "inspect_observation_layer_base",
    "load_observation_authoring_layer",
    "save_observation_authoring_layer",
]
