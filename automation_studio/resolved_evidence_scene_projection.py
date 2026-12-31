from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable, Mapping

from automation_studio.evidence_resolution import ACCEPTED, HELD, REJECTED, ResolvedEvidence

RESOLVED_EVIDENCE_SCENE_PROJECTION_SCHEMA = "resolved_evidence_scene_projection_v0_1"
RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT = "accepted_resolved_evidence_only_neutral_scene_projection_v0_1"


def _identity_key(item: ResolvedEvidence) -> tuple[str, ...]:
    if item.output_kind == "entity_position":
        return (item.output_kind, item.semantic_role or item.class_name, item.entity_id or item.class_name)
    if item.output_kind == "presence_flag":
        return (item.output_kind, item.scene_path)
    if item.output_kind == "scalar_measurement":
        return (item.output_kind, item.scene_path, item.scalar_unit)
    if item.output_kind == "text_observation":
        return (item.output_kind, item.scene_path)
    return (item.output_kind, item.class_name, item.entity_id, item.scene_path)


def _set_nested(root: dict[str, Any], path: str, value: Any, *, prefix: str) -> None:
    parts = [part for part in str(path or "").split(".") if part]
    if len(parts) < 2 or parts[0] != prefix:
        raise ValueError(f"projection path must start with {prefix}.")
    current = root
    for part in parts[1:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = value


@dataclass(frozen=True)
class ResolvedEvidenceSceneProjection:
    ok: bool
    frame_id: str
    coordinate_space: str
    accepted_records: tuple[ResolvedEvidence, ...]
    held_records: tuple[ResolvedEvidence, ...]
    rejected_records: tuple[ResolvedEvidence, ...]
    entities: tuple[dict[str, Any], ...]
    facts: dict[str, Any]
    ui: dict[str, Any]
    text: dict[str, Any]
    measurements: dict[str, Any]
    evidence_ids: tuple[str, ...]
    projection_records: tuple[dict[str, Any], ...]
    projection_errors: tuple[dict[str, Any], ...]
    evidence_summary: dict[str, Any]
    source_stack_summary: dict[str, Any]
    conflict_summary: dict[str, Any]
    schema_version: str = RESOLVED_EVIDENCE_SCENE_PROJECTION_SCHEMA
    contract: str = RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "frame_id": self.frame_id,
            "coordinate_space": self.coordinate_space,
            "accepted_record_count": len(self.accepted_records),
            "held_record_count": len(self.held_records),
            "rejected_record_count": len(self.rejected_records),
            "entities": [dict(item) for item in self.entities],
            "facts": dict(self.facts),
            "ui": dict(self.ui),
            "measurements": dict(self.measurements),
            "evidence_ids": list(self.evidence_ids),
            "projection_records": [dict(item) for item in self.projection_records],
            "projection_errors": [dict(item) for item in self.projection_errors],
            "evidence_summary": dict(self.evidence_summary),
            "source_stack_summary": dict(self.source_stack_summary),
            "conflict_summary": dict(self.conflict_summary),
            "accepted_only": True,
        }
        if self.text:
            payload["text"] = dict(self.text)
        return payload


class ResolvedEvidenceSceneProjector:
    """Project accepted ResolvedEvidence into neutral SceneState fields.

    This component has no capture, DetectionBus, fusion, policy, Controller, or
    input authority. Held/rejected records are retained only in diagnostics.
    Duplicate accepted semantic identities fail closed instead of silently
    overwriting a SceneState path.
    """

    def project(
        self,
        records: Iterable[ResolvedEvidence],
        *,
        frame_id: str,
        coordinate_space: str,
        coordinate_reference: Mapping[str, Any] | None = None,
        observation_id: str = "",
    ) -> ResolvedEvidenceSceneProjection:
        values = list(records)
        accepted = [item for item in values if item.status == ACCEPTED]
        held = [item for item in values if item.status == HELD]
        rejected = [item for item in values if item.status == REJECTED]
        projection_errors: list[dict[str, Any]] = []
        projection_records: list[dict[str, Any]] = []
        entities: list[dict[str, Any]] = []
        facts: dict[str, Any] = {}
        ui: dict[str, Any] = {}
        text: dict[str, Any] = {}
        measurements: dict[str, Any] = {}

        groups: dict[tuple[str, ...], list[ResolvedEvidence]] = {}
        for item in accepted:
            groups.setdefault(_identity_key(item), []).append(item)

        semantic_items = [
            item for item in accepted
            if item.output_kind in {"presence_flag", "scalar_measurement", "text_observation"} and str(item.scene_path or "")
        ]
        path_records: dict[str, list[ResolvedEvidence]] = {}
        for item in semantic_items:
            path_records.setdefault(str(item.scene_path), []).append(item)
        semantic_paths = sorted(path_records)
        colliding_paths: set[str] = set()
        for path, path_items in sorted(path_records.items()):
            identities = {_identity_key(item) for item in path_items}
            if len(identities) > 1:
                colliding_paths.add(path)
                projection_errors.append({
                    "reason": "semantic_scene_path_exact_collision",
                    "path": path,
                    "evidence_ids": [item.evidence_id for item in path_items],
                    "identities": [list(identity) for identity in sorted(identities)],
                })
        for index, lhs in enumerate(semantic_paths):
            for rhs in semantic_paths[index + 1:]:
                if rhs.startswith(lhs + ".") or lhs.startswith(rhs + "."):
                    colliding_paths.update({lhs, rhs})
                    projection_errors.append({
                        "reason": "semantic_scene_path_prefix_collision",
                        "paths": sorted([lhs, rhs]),
                    })

        for identity, group in sorted(groups.items(), key=lambda pair: pair[0]):
            if len(group) != 1:
                projection_errors.append({
                    "reason": "duplicate_accepted_semantic_identity",
                    "identity": list(identity),
                    "evidence_ids": [item.evidence_id for item in group],
                    "source_event_ids": [event_id for item in group for event_id in item.source_event_ids],
                })
                continue
            item = group[0]
            if item.scene_path and item.scene_path in colliding_paths:
                continue
            if (item.observation_id and item.observation_id != observation_id) or (item.frame_id != str(frame_id) and not (item.observation_id == observation_id and observation_id and not item.frame_id)):
                projection_errors.append({"reason": "accepted_frame_mismatch", "evidence_id": item.evidence_id, "actual": item.frame_id, "expected": str(frame_id)})
                continue
            if item.coordinate_space != str(coordinate_space):
                projection_errors.append({"reason": "accepted_coordinate_space_mismatch", "evidence_id": item.evidence_id, "actual": item.coordinate_space, "expected": str(coordinate_space)})
                continue
            if item.coordinate_reference != dict(coordinate_reference or {}):
                projection_errors.append({"reason": "accepted_coordinate_reference_mismatch", "evidence_id": item.evidence_id})
                continue

            common = {
                "evidence_id": item.evidence_id,
                "output_kind": item.output_kind,
                "source_event_ids": list(item.source_event_ids),
                "source_observer_ids": list(item.source_observer_ids),
                "source_types": list(item.source_types),
                "source_count": int(item.source_count),
                "fusion_policy_id": item.fusion_policy_id,
                "fusion_method": item.fusion_method,
                "resolution_reason": item.resolution_reason,
            }
            if item.output_kind == "entity_position" and item.resolved_position is not None:
                entity = {
                    "entity_id": item.entity_id,
                    "role": item.semantic_role or "entity",
                    **({"coordinate_space": item.coordinate_space, "coordinate_reference": dict(item.coordinate_reference)}
                       if item.coordinate_reference else {}),
                    # Accepted entity_position evidence is proof of current-frame
                    # visibility.  Keep this explicit so downstream consumers do
                    # not have to manufacture TRUE from a missing field.
                    "visible": True,
                    "position": {"x": float(item.resolved_position.get("x", 0.0)), "y": float(item.resolved_position.get("y", 0.0))},
                    "confidence": float(item.confidence),
                    "evidence_ids": [item.evidence_id],
                    "source_event_ids": list(item.source_event_ids),
                    "source_observer_ids": list(item.source_observer_ids),
                    "source_types": list(item.source_types),
                    "source_count": int(item.source_count),
                    "fusion_policy_id": item.fusion_policy_id,
                    "fusion_method": item.fusion_method,
                }
                # Detector instance ids describe this frame, not a persistent
                # world identity. Association remains owned by TemporalSceneState.
                provenance = [dict(p) for p in item.source_provenance]
                is_structured = any(
                    p.get("observer_type") in {"structured_state_file", "structured_state_memory"}
                    for p in provenance
                )
                if item.entity_attributes:
                    entity["attributes"] = dict(item.entity_attributes)
                if item.resolved_bbox and (
                    float(item.resolved_bbox.get("width", 0.0)) > 1.0
                    or float(item.resolved_bbox.get("height", 0.0)) > 1.0
                ):
                    entity["bbox"] = dict(item.resolved_bbox)
                class_labels = [str(p.get("class_label", "") or "") for p in provenance if p.get("class_label")]
                if is_structured and class_labels:
                    entity["class_label"] = class_labels[0]
                if item.observation_id:
                    entity["last_seen_observation_id"] = item.observation_id
                    entity["source_provenance"] = provenance
                # A matched patch describes the whole crop. A colour component's
                # bounding box can include a different, overlapping actor.
                elif any(p.get("observer_type") == "rgb_patch_template" and "visual_identity" in p
                         for p in provenance):
                    entity["source_provenance"] = provenance
                if any(p.get("observer_type") == "yolo_detect" for p in provenance):
                    import json
                    entity.update({
                        "source_identity_scope": "frame",
                        "source_provenance": provenance,
                        "temporal_association_key": json.dumps([
                            item.class_name, sorted(item.source_observer_ids),
                            sorted((str(p.get("model_resource_id", "")),
                                str(p.get("resource_revision", "")), str(p.get("class_id", "")))
                                for p in provenance),
                        ], sort_keys=True, separators=(",", ":")),
                    })
                elif not is_structured and item.semantic_role in {"enemy", "boss", "door", "loot", "interactable"}:
                    entity.update(source_identity_scope="frame",
                                  temporal_association_key=item.entity_id.split(":", 1)[0])
                entities.append(entity)
                projection_records.append({**common, "scene_target": f"entities.{item.entity_id}"})
            elif item.output_kind == "presence_flag" and item.scene_path:
                if item.scene_path.startswith("facts."):
                    _set_nested(facts, item.scene_path, item.presence_value, prefix="facts")
                elif item.scene_path.startswith("ui."):
                    _set_nested(ui, item.scene_path, item.presence_value, prefix="ui")
                else:
                    projection_errors.append({
                        "reason": "semantic_scene_path_root_unsupported",
                        "evidence_id": item.evidence_id,
                        "scene_path": item.scene_path,
                    })
                    continue
                projection_records.append({**common, "scene_target": item.scene_path, "projected_value": item.presence_value})
            elif item.output_kind == "scalar_measurement" and item.scene_path and item.scalar_value is not None:
                value = {"value": float(item.scalar_value), "unit": str(item.scalar_unit or "ratio"), "evidence_ids": [item.evidence_id]}
                _set_nested(measurements, item.scene_path, value, prefix="measurements")
                projection_records.append({**common, "scene_target": item.scene_path, "projected_value": dict(value)})
            elif item.output_kind == "text_observation" and item.scene_path:
                if not item.scene_path.startswith("text."):
                    projection_errors.append({
                        "reason": "semantic_scene_path_root_unsupported",
                        "evidence_id": item.evidence_id,
                        "scene_path": item.scene_path,
                    })
                    continue
                value = {
                    "value": str(item.text_value),
                    "lines": list(item.text_lines),
                    "words": [dict(row) for row in item.text_words],
                    "boxes": [dict(row) for row in item.text_boxes],
                    "point": (
                        dict(item.resolved_position)
                        if item.resolved_position is not None
                        else None
                    ),
                    "box": (
                        dict(item.resolved_bbox)
                        if item.resolved_bbox is not None
                        else None
                    ),
                    "confidence": float(item.confidence),
                    "frame_id": str(item.frame_id),
                    "coordinate_space": str(item.coordinate_space),
                    "evidence_ids": [item.evidence_id],
                    "source_event_ids": list(item.source_event_ids),
                    "source_observer_ids": list(item.source_observer_ids),
                    "source_types": list(item.source_types),
                    "source_count": int(item.source_count),
                    "fusion_policy_id": item.fusion_policy_id,
                    "fusion_method": item.fusion_method,
                    "source_provenance": [
                        dict(row) for row in item.source_provenance
                    ],
                }
                # Only a whole accepted fraction can provide a count. The task
                # author selects this field explicitly for completed/total UI.
                fraction = re.fullmatch(r"\s*([0-9]{1,9})\s*[/／]\s*([0-9]{1,9})\s*", item.text_value)
                if fraction:
                    current, total = map(int, fraction.groups())
                    if current <= total and total > 0:
                        value["remaining"] = total - current
                _set_nested(text, item.scene_path, value, prefix="text")
                projection_records.append({
                    **common,
                    "scene_target": item.scene_path,
                    "projected_value": dict(value),
                })
            else:
                projection_errors.append({"reason": "accepted_payload_not_projectable", "evidence_id": item.evidence_id, "output_kind": item.output_kind})

        reasons: dict[str, int] = {}
        for item in values:
            reasons[item.resolution_reason] = reasons.get(item.resolution_reason, 0) + 1
        source_event_ids = list(dict.fromkeys(event_id for item in accepted for event_id in item.source_event_ids))
        observer_ids = list(dict.fromkeys(observer_id for item in accepted for observer_id in item.source_observer_ids))
        source_types = list(dict.fromkeys(source_type for item in accepted for source_type in item.source_types))
        backend_generations = sorted({item.backend_generation for item in accepted if item.backend_generation is not None})
        device_generations = sorted({item.device_generation for item in accepted if item.device_generation is not None})
        window_generations = sorted({item.window_generation for item in accepted if item.window_generation is not None})
        conflict_records = [item for item in values if item.status != ACCEPTED or bool(item.conflict_details)]
        conflict_summary = {
            "held_count": len(held),
            "rejected_count": len(rejected),
            "conflict_record_count": len(conflict_records),
            "conflict_reasons": {key: value for key, value in reasons.items() if key != "accepted_single_source" and not key.startswith("fused_consistent")},
            "conflicts": [
                {
                    "evidence_id": item.evidence_id,
                    "status": item.status,
                    "reason": item.resolution_reason,
                    "fusion_group_key": item.fusion_group_key,
                    "source_event_ids": list(item.source_event_ids),
                    "source_observer_ids": list(item.source_observer_ids),
                    "details": dict(item.conflict_details or {}),
                }
                for item in conflict_records
            ],
        }
        evidence_summary = {
            "resolved_count": len(values),
            "accepted_count": len(accepted),
            "held_count": len(held),
            "rejected_count": len(rejected),
            "projected_count": len(projection_records),
            "projection_error_count": len(projection_errors),
            "resolution_reasons": reasons,
        }
        source_stack_summary = {
            "accepted_evidence_count": len(accepted),
            "accepted_source_event_count": len(source_event_ids),
            "observer_ids": observer_ids,
            "source_types": source_types,
            "output_kinds": sorted({item.output_kind for item in accepted}),
            "fused_record_count": sum(item.source_count > 1 for item in accepted),
            "multi_source_record_count": sum(item.source_count > 1 for item in accepted),
            "backend_ids": sorted({item.backend_id for item in accepted if item.backend_id}),
            "backend_generations": backend_generations,
            "device_generations": device_generations,
            "window_generations": window_generations,
            "frame_ids": sorted({item.frame_id for item in accepted}),
            "coordinate_spaces": sorted({item.coordinate_space for item in accepted}),
        }
        return ResolvedEvidenceSceneProjection(
            ok=not projection_errors,
            frame_id=str(frame_id),
            coordinate_space=str(coordinate_space),
            accepted_records=tuple(accepted),
            held_records=tuple(held),
            rejected_records=tuple(rejected),
            entities=tuple(entities),
            facts=facts,
            ui=ui,
            text=text,
            measurements=measurements,
            evidence_ids=tuple(item.evidence_id for item in accepted),
            projection_records=tuple(projection_records),
            projection_errors=tuple(projection_errors),
            evidence_summary=evidence_summary,
            source_stack_summary=source_stack_summary,
            conflict_summary=conflict_summary,
        )


__all__ = [
    "RESOLVED_EVIDENCE_SCENE_PROJECTION_SCHEMA",
    "RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT",
    "ResolvedEvidenceSceneProjection",
    "ResolvedEvidenceSceneProjector",
]
