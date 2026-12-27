from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

SEMANTIC_ACTION_TARGET_BINDING_SCHEMA = "semantic_action_target_binding_v0_1"
TARGET_BOUND_VERIFICATION_SCOPE = "bound_target"
SCENE_VERIFICATION_SCOPE = "scene"


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def target_identity(value: Mapping[str, Any] | None) -> str:
    raw = _mapping(value)
    metadata = _mapping(raw.get("metadata"))
    target = _mapping(raw.get("target"))
    return str(
        raw.get("target_identity")
        or raw.get("track_id")
        or raw.get("stable_identity")
        or raw.get("entity_id")
        or metadata.get("target_identity")
        or metadata.get("target_track_id")
        or target.get("target_identity")
        or target.get("track_id")
        or target.get("stable_identity")
        or target.get("entity_id")
        or ""
    )




def target_identity_components(value: Mapping[str, Any] | None) -> dict[str, str]:
    raw = _mapping(value)
    metadata = _mapping(raw.get("metadata"))
    nested_target = _mapping(raw.get("target"))
    nested_metadata = _mapping(nested_target.get("metadata"))
    track_id = str(
        raw.get("track_id")
        or raw.get("stable_identity")
        or metadata.get("target_track_id")
        or nested_target.get("track_id")
        or nested_target.get("stable_identity")
        or nested_metadata.get("target_track_id")
        or ""
    )
    entity_id = str(
        raw.get("entity_id")
        or metadata.get("target_entity_id")
        or nested_target.get("entity_id")
        or nested_metadata.get("target_entity_id")
        or ""
    )
    return {
        "target_identity": target_identity(raw),
        "track_id": track_id,
        "entity_id": entity_id,
    }


def target_entity_matches(
    bound_target: Mapping[str, Any] | None,
    entity: Mapping[str, Any] | None,
) -> bool:
    if not isinstance(entity, Mapping):
        return False
    expected = target_identity_components(bound_target)
    actual_track = str(entity.get("track_id") or entity.get("stable_identity") or "")
    actual_entity = str(entity.get("entity_id") or "")

    # When the bound target carried concrete instance components, all available
    # components must still match.  This prevents a recycled tracker id or a
    # re-created entity id from silently substituting a different instance.
    if expected["track_id"] and actual_track != expected["track_id"]:
        return False
    if expected["entity_id"] and actual_entity != expected["entity_id"]:
        return False
    if expected["track_id"] or expected["entity_id"]:
        return True

    wanted = str(expected["target_identity"] or "")
    if not wanted:
        return False
    return wanted in {actual_track, actual_entity}

def build_semantic_action_target_binding(
    *,
    target_ref: Mapping[str, Any],
    entity: Mapping[str, Any],
    scene_identity: Mapping[str, Any],
    frame_id: str,
    coordinate_space: str,
    evidence_ids: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    identity = target_identity(entity) or target_identity(target_ref)
    position_raw = entity.get("position")
    position = dict(position_raw) if isinstance(position_raw, Mapping) else {}
    return {
        "schema_version": SEMANTIC_ACTION_TARGET_BINDING_SCHEMA,
        "target_identity": identity,
        "entity_id": str(entity.get("entity_id", target_ref.get("entity_id", "")) or ""),
        "track_id": str(
            entity.get("track_id", entity.get("stable_identity", target_ref.get("track_id", "")))
            or ""
        ),
        "semantic_kind": str(target_ref.get("semantic_kind", entity.get("role", "entity")) or "entity"),
        "entity_role": str(entity.get("role", target_ref.get("entity_role", "entity")) or "entity"),
        "coordinate_space": str(coordinate_space or ""),
        "position": position,
        "frame_id": str(frame_id or ""),
        "scene_identity": dict(scene_identity),
        "evidence_ids": [str(item) for item in evidence_ids if str(item)],
        "source_observer_ids": [
            str(item) for item in list(entity.get("source_observer_ids", []) or []) if str(item)
        ],
    }


def normalize_semantic_action_target_binding(value: Any) -> dict[str, Any]:
    raw = _mapping(value)
    if not raw:
        return {}
    if str(raw.get("schema_version", "") or "") != SEMANTIC_ACTION_TARGET_BINDING_SCHEMA:
        return {}
    identity = target_identity(raw)
    if not identity:
        return {}
    result = dict(raw)
    result["target_identity"] = identity
    return result


def find_scene_target_entity(scene_state: Mapping[str, Any], bound_target: Mapping[str, Any]) -> dict[str, Any] | None:
    if not target_identity_components(bound_target)["target_identity"]:
        return None
    for raw in list(scene_state.get("entities", []) or []):
        if not isinstance(raw, Mapping):
            continue
        entity = dict(raw)
        if target_entity_matches(bound_target, entity):
            return entity
    return None


def rebind_temporal_target(
    scene_state: Mapping[str, Any], bound_target: Mapping[str, Any],
) -> dict[str, Any]:
    """Resolve a selected Track to this frame's *accepted* detection instance.

    This explicit owner-side operation does not relax target_entity_matches.
    A Track alone, a retained bbox, or an entity-id collision is insufficient.
    Callers must obtain scene_state from the current formal observation owner.
    """
    from automation_studio.temporal_scene_state import TEMPORAL_SCENE_STATE_SCHEMA
    from automation_studio.evidence_resolution import ACCEPTED

    binding = normalize_semantic_action_target_binding(bound_target)
    components = target_identity_components(binding)
    temporal = _mapping(scene_state.get("temporal_scene"))
    frame_id = str(scene_state.get("frame_id", ""))
    if (not binding or not components["track_id"] or scene_state.get("fresh") is not True
            or not target_lineage_compatible(scene_state, binding)
            or temporal.get("schema_version") != TEMPORAL_SCENE_STATE_SCHEMA
            or temporal.get("ok") is not True
            or str(temporal.get("frame_id", "")) != frame_id
            or temporal.get("observed_at_ms") != scene_state.get("observed_at_ms")):
        raise ValueError("TARGET_TEMPORAL_PROVENANCE_REQUIRED")
    identity = _scene_generation_identity(scene_state)
    source = _mapping(temporal.get("source_identity"))
    if any(source.get(key) != value for key, value in identity.items()):
        raise ValueError("TARGET_TEMPORAL_LINEAGE_MISMATCH")
    if binding.get("model_bindings") != source.get("model_bindings"):
        raise ValueError("TARGET_MODEL_REVISION_CHANGED")
    track_id = components["track_id"]
    current = [dict(row) for row in temporal.get("current_entities", [])
               if isinstance(row, Mapping) and row.get("track_id") == track_id]
    entities = [dict(row) for row in scene_state.get("entities", [])
                if isinstance(row, Mapping) and row.get("track_id") == track_id]
    if len(current) != 1 or len(entities) != 1 or current[0] != entities[0]:
        raise ValueError("TARGET_CURRENT_ASSOCIATION_NOT_UNIQUE")
    entity = current[0]
    if (entity.get("visible") is not True
            or str(entity.get("last_seen_frame_id", "")) != frame_id
            or entity.get("continuity") not in {"new", "continued"}
            or not entity.get("entity_id")
            or entity.get("role") != binding.get("entity_role")):
        raise ValueError("TARGET_NOT_CURRENTLY_VISIBLE")
    origin = {key: entity.get(key) for key in ("first_seen_frame_id", "first_seen_ms")}
    if origin != binding.get("track_origin"):
        raise ValueError("TARGET_TRACK_ORIGIN_CHANGED")
    provenance = list(entity.get("source_provenance", []) or [])
    if not provenance or provenance != binding.get("source_provenance"):
        raise ValueError("TARGET_OBSERVER_OR_MODEL_CHANGED")
    evidence_ids = list(entity.get("evidence_ids", []) or [])
    records = _mapping(scene_state.get("perception")).get("resolved_evidence", [])
    accepted = {str(row.get("evidence_id")): row for row in records
                if isinstance(row, Mapping) and row.get("status") == ACCEPTED
                and str(row.get("frame_id", "")) == frame_id
                and str(row.get("entity_id", "")) == str(entity["entity_id"])}
    if not evidence_ids or any(str(ref) not in accepted for ref in evidence_ids):
        raise ValueError("TARGET_ACCEPTED_CURRENT_EVIDENCE_REQUIRED")
    rebound = build_semantic_action_target_binding(
        target_ref=binding, entity=entity, scene_identity=identity,
        frame_id=frame_id, coordinate_space=str(identity["coordinate_space"]),
        evidence_ids=evidence_ids,
    )
    rebound.update(model_bindings=source["model_bindings"], source_provenance=provenance, track_origin=origin)
    return rebound



def _scene_generation_identity(scene_state: Mapping[str, Any]) -> dict[str, Any]:
    perception = _mapping(scene_state.get("perception"))
    manifest = _mapping(perception.get("frame_manifest"))
    return {
        "materialization_id": str(manifest.get("materialization_id", "") or ""),
        "source_generation": manifest.get("source_generation", 0),
        "backend_generation": manifest.get("backend_generation", 0),
        "device_generation": manifest.get("device_generation", 0),
        "window_generation": manifest.get("window_generation", 0),
        "coordinate_space": str(
            scene_state.get("coordinate_space", manifest.get("coordinate_space", "")) or ""
        ),
    }


def target_lineage_compatible(
    scene_state: Mapping[str, Any], bound_target: Mapping[str, Any] | None
) -> bool:
    normalized = normalize_semantic_action_target_binding(bound_target)
    expected = _mapping(normalized.get("scene_identity"))
    if not normalized or not expected:
        return False
    actual = _scene_generation_identity(scene_state)
    for key in (
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
    ):
        left = expected.get(key)
        right = actual.get(key)
        if left in (None, ""):
            continue
        if str(left) != str(right):
            return False
    return True

def read_path_with_presence(payload: Any, path: str) -> tuple[bool, Any]:
    current = payload
    parts = [part for part in str(path or "").split(".") if part]
    if not parts:
        return False, None
    for part in parts:
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            return False, None
    return True, current


def read_path(payload: Any, path: str) -> Any:
    return read_path_with_presence(payload, path)[1]


@dataclass(frozen=True)
class VerificationObservation:
    value: Any
    path_present: bool = False
    target_identity: str = ""
    target_present: bool = False
    target_visible: bool = False
    lineage_compatible: bool = True
    scope: str = SCENE_VERIFICATION_SCOPE


def verification_observation(
    scene_state: Mapping[str, Any],
    verification: Mapping[str, Any],
    *,
    bound_target: Mapping[str, Any] | None = None,
) -> VerificationObservation:
    scope = str(verification.get("scope", SCENE_VERIFICATION_SCOPE) or SCENE_VERIFICATION_SCOPE).strip().lower()
    path = str(verification.get("path", "") or "").strip()
    if scope != TARGET_BOUND_VERIFICATION_SCOPE:
        present, value = read_path_with_presence(scene_state, path)
        return VerificationObservation(
            value=value,
            path_present=present,
            scope=SCENE_VERIFICATION_SCOPE,
        )

    normalized = normalize_semantic_action_target_binding(bound_target)
    identity = target_identity(normalized)
    lineage_compatible = target_lineage_compatible(scene_state, normalized)
    entity = (
        find_scene_target_entity(scene_state, normalized)
        if normalized and lineage_compatible
        else None
    )
    present = entity is not None
    visible_observed = bool(entity is not None and "visible" in entity)
    visible = bool(visible_observed and entity.get("visible") is True)
    if path in {"$exists", "exists", "$present", "present"}:
        value: Any = present
        path_present = True
    elif path in {"$visible", "visible"}:
        value = visible if visible_observed else None
        path_present = visible_observed
    elif entity is None:
        value = None
        path_present = False
    else:
        path_present, value = read_path_with_presence(entity, path)
    return VerificationObservation(
        value=value,
        path_present=path_present,
        target_identity=identity,
        target_present=present,
        target_visible=visible,
        lineage_compatible=lineage_compatible,
        scope=TARGET_BOUND_VERIFICATION_SCOPE,
    )


__all__ = [
    "SCENE_VERIFICATION_SCOPE",
    "SEMANTIC_ACTION_TARGET_BINDING_SCHEMA",
    "TARGET_BOUND_VERIFICATION_SCOPE",
    "VerificationObservation",
    "build_semantic_action_target_binding",
    "find_scene_target_entity",
    "normalize_semantic_action_target_binding",
    "read_path",
    "read_path_with_presence",
    "rebind_temporal_target",
    "target_identity",
    "target_identity_components",
    "target_entity_matches",
    "target_lineage_compatible",
    "verification_observation",
]
