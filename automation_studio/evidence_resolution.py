from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping

EVIDENCE_RESOLUTION_PROFILE_SCHEMA = "evidence_resolution_profile_v0_1"
RESOLVED_EVIDENCE_SCHEMA = "resolved_evidence_v0_1"
EVIDENCE_RESOLUTION_CONTRACT = "detection_event_provenance_freshness_to_resolved_evidence_v0_1"

ACCEPTED = "accepted"
HELD = "held"
REJECTED = "rejected"

BBOX_ANCHORS = ('center', 'top_left', 'top_right', 'bottom_left', 'bottom_right', 'bottom_center', 'top_center')


def bbox_anchor_xy(left: float, top: float, right: float, bottom: float, anchor: str) -> tuple[float, float]:
    """Existing x+width/y+height box-edge convention; no physical grounding claim."""
    fx, fy = {'center': (.5, .5), 'top_center': (.5, 0), 'top_left': (0, 0), 'top_right': (1, 0),
              'bottom_left': (0, 1), 'bottom_right': (1, 1), 'bottom_center': (.5, 1)}[anchor]
    return left + (right - left) * fx, top + (bottom - top) * fy


@dataclass(frozen=True)
class EvidenceResolutionProfile:
    profile_id: str
    required_coordinate_space: str
    max_evidence_age_ms: int = 1000
    minimum_confidence: float = 0.5
    low_confidence_status: str = HELD
    required_scope: str = "perception"
    required_source_type: str = "observer"
    require_frame_match: bool = True
    require_generation_match: bool = True
    schema_version: str = EVIDENCE_RESOLUTION_PROFILE_SCHEMA
    required_coordinate_reference: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(
        cls,
        value: Mapping[str, Any],
        *,
        default_coordinate_space: str = "screen",
        default_max_evidence_age_ms: int = 1000,
        default_minimum_confidence: float = 0.5,
    ) -> "EvidenceResolutionProfile":
        if not isinstance(value, Mapping):
            raise TypeError("evidence_resolution_profile must be an object")
        schema = str(value.get("schema_version", EVIDENCE_RESOLUTION_PROFILE_SCHEMA) or EVIDENCE_RESOLUTION_PROFILE_SCHEMA)
        if schema != EVIDENCE_RESOLUTION_PROFILE_SCHEMA:
            raise ValueError(f"unsupported evidence resolution profile schema: {schema}")
        profile_id = str(value.get("profile_id", "default_evidence_resolution") or "")
        if not profile_id:
            raise ValueError("evidence_resolution_profile.profile_id must be non-empty")
        coordinate_space = str(value.get("required_coordinate_space", default_coordinate_space) or "")
        from automation_studio.position_reference import coordinate_reference
        reference = coordinate_reference(coordinate_space, value.get("required_coordinate_reference"))
        if not coordinate_space:
            raise ValueError("evidence_resolution_profile.required_coordinate_space must be non-empty")
        low_status = str(value.get("low_confidence_status", HELD) or HELD)
        if low_status not in {HELD, REJECTED}:
            raise ValueError("evidence_resolution_profile.low_confidence_status must be held or rejected")
        required_scope = str(value.get("required_scope", "perception") or "")
        required_source_type = str(value.get("required_source_type", "observer") or "")
        if not required_scope or not required_source_type:
            raise ValueError("evidence resolution scope and source type must be non-empty")
        return cls(
            profile_id=profile_id,
            required_coordinate_space=coordinate_space,
            required_coordinate_reference=reference,
            max_evidence_age_ms=max(1, int(value.get("max_evidence_age_ms", default_max_evidence_age_ms) or 1)),
            minimum_confidence=max(0.0, min(1.0, float(value.get("minimum_confidence", default_minimum_confidence) or 0.0))),
            low_confidence_status=low_status,
            required_scope=required_scope,
            required_source_type=required_source_type,
            require_frame_match=bool(value.get("require_frame_match", True)),
            require_generation_match=bool(value.get("require_generation_match", True)),
            schema_version=schema,
        )

    @classmethod
    def default_for(
        cls,
        *,
        coordinate_space: str,
        max_evidence_age_ms: int,
        minimum_confidence: float,
        reference: Mapping[str, Any] | None = None,
    ) -> "EvidenceResolutionProfile":
        return cls.from_dict(
            {
                "profile_id": "implicit_compatibility_evidence_resolution",
                "required_coordinate_space": coordinate_space,
                **({"required_coordinate_reference": dict(reference)} if reference else {}),
                "max_evidence_age_ms": max_evidence_age_ms,
                "minimum_confidence": minimum_confidence,
                "low_confidence_status": HELD,
            },
            default_coordinate_space=coordinate_space,
            default_max_evidence_age_ms=max_evidence_age_ms,
            default_minimum_confidence=minimum_confidence,
        )

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        if not self.required_coordinate_reference:
            value.pop("required_coordinate_reference")
        return value


@dataclass(frozen=True)
class ResolvedEvidence:
    evidence_id: str
    frame_id: str
    observed_at_monotonic: float
    expires_at_monotonic: float
    class_name: str
    semantic_role: str
    entity_id: str
    output_kind: str
    resolved_position: dict[str, float] | None
    scalar_value: float | None
    scalar_unit: str
    presence_value: Any
    scene_path: str
    coordinate_space: str
    source_event_ids: tuple[str, ...]
    source_observer_ids: tuple[str, ...]
    source_types: tuple[str, ...]
    backend_id: str
    backend_generation: int | None
    device_generation: int | None
    window_generation: int | None
    confidence: float
    status: str
    resolution_reason: str
    fusion_policy_id: str = ""
    fusion_group_key: str = ""
    fusion_method: str = "single_source"
    source_count: int = 1
    selected_source_event_id: str = ""
    conflict_details: dict[str, Any] | None = None
    source_generation: int | None = None
    materialization_id: str = ""
    resolved_bbox: dict[str, float] | None = None
    source_provenance: tuple[dict[str, Any], ...] = ()
    text_value: str = ""
    text_lines: tuple[str, ...] = ()
    text_words: tuple[dict[str, Any], ...] = ()
    text_boxes: tuple[dict[str, Any], ...] = ()
    coordinate_reference: dict[str, Any] = field(default_factory=dict)
    observation_id: str = ""
    entity_attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "evidence_id": self.evidence_id,
            "frame_id": self.frame_id,
            "observed_at_monotonic": self.observed_at_monotonic,
            "expires_at_monotonic": self.expires_at_monotonic,
            "class_name": self.class_name,
            "semantic_role": self.semantic_role,
            "entity_id": self.entity_id,
            "output_kind": self.output_kind,
            "resolved_position": dict(self.resolved_position) if self.resolved_position is not None else None,
            "scalar_value": self.scalar_value,
            "scalar_unit": self.scalar_unit,
            "presence_value": self.presence_value,
            "scene_path": self.scene_path,
            "coordinate_space": self.coordinate_space,
            "source_event_ids": list(self.source_event_ids),
            "source_observer_ids": list(self.source_observer_ids),
            "source_types": list(self.source_types),
            "backend_id": self.backend_id,
            "backend_generation": self.backend_generation,
            "device_generation": self.device_generation,
            "window_generation": self.window_generation,
            "confidence": self.confidence,
            "status": self.status,
            "resolution_reason": self.resolution_reason,
            "fusion_policy_id": self.fusion_policy_id,
            "fusion_group_key": self.fusion_group_key,
            "fusion_method": self.fusion_method,
            "source_count": self.source_count,
            "selected_source_event_id": self.selected_source_event_id,
            "conflict_details": dict(self.conflict_details or {}),
            "source_generation": self.source_generation,
            "materialization_id": self.materialization_id,
            "resolved_bbox": dict(self.resolved_bbox) if self.resolved_bbox else None,
            "source_provenance": [dict(item) for item in self.source_provenance],
            "schema_version": RESOLVED_EVIDENCE_SCHEMA,
        }
        if self.observation_id:
            data["observation_id"] = self.observation_id
        if self.coordinate_reference:
            data["coordinate_reference"] = dict(self.coordinate_reference)
        if self.entity_attributes:
            data["entity_attributes"] = dict(self.entity_attributes)
        if self.output_kind == "text_observation":
            data["text_value"] = str(self.text_value)
            data["text_lines"] = list(self.text_lines)
            data["text_words"] = [dict(item) for item in self.text_words]
            data["text_boxes"] = [dict(item) for item in self.text_boxes]
        return data


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _manifest_generation(frame_manifest: Mapping[str, Any], key: str) -> int | None:
    direct = _int_or_none(frame_manifest.get(key))
    if direct is not None:
        return direct
    metadata = frame_manifest.get("metadata", {})
    if isinstance(metadata, Mapping):
        return _int_or_none(metadata.get(key))
    return None


def _stable_evidence_id(event_id: str, status: str, reason: str) -> str:
    digest = hashlib.sha256(f"{event_id}:{status}:{reason}".encode("utf-8")).hexdigest()[:18]
    return f"resolved_{digest}"


class EvidenceResolver:
    """Typed in-process DetectionEvent -> ResolvedEvidence gate.

    It has no bus, capture, policy, controller, or input authority. It validates
    one claimed DetectionBus envelope against the active frame manifest and the
    saved Blueprint evidence-resolution profile, then returns an auditable
    accepted/held/rejected record.
    """

    def __init__(self, profile: EvidenceResolutionProfile) -> None:
        self.profile = profile

    def resolve(
        self,
        envelopes: Iterable[Mapping[str, Any]],
        *,
        frame_manifest: Mapping[str, Any],
        now_monotonic: float,
        observation_manifest: Mapping[str, Any] | None = None,
    ) -> list[ResolvedEvidence]:
        return [self.resolve_one(item, frame_manifest=frame_manifest, now_monotonic=now_monotonic, observation_manifest=observation_manifest) for item in envelopes]

    def resolve_one(
        self,
        envelope: Mapping[str, Any],
        *,
        frame_manifest: Mapping[str, Any],
        now_monotonic: float,
        observation_manifest: Mapping[str, Any] | None = None,
    ) -> ResolvedEvidence:
        event_id = str(envelope.get("event_id", "") or "")
        payload = envelope.get("payload", {})
        payload = dict(payload) if isinstance(payload, Mapping) else {}
        output = payload.get("output", {})
        output = dict(output) if isinstance(output, Mapping) else {}
        provenance = envelope.get("target_provenance", {})
        provenance = dict(provenance) if isinstance(provenance, Mapping) else {}

        frame_id = str(envelope.get("frame_id", "") or "")
        expected_frame_id = str(frame_manifest.get("frame_id", "") or "")
        coordinate_space = str(envelope.get("coordinate_space", "") or "")
        reference = dict(payload.get("coordinate_reference", {}) or {})
        confidence = max(0.0, min(1.0, float(payload.get("confidence", payload.get("score", 0.0)) or 0.0)))
        observed_at = float(envelope.get("timestamp_monotonic", now_monotonic) or now_monotonic)
        expires_at = float(envelope.get("expires_at_monotonic", observed_at) or observed_at)
        event_age_ms = max(0.0, (float(now_monotonic) - observed_at) * 1000.0)
        frame_age_ms = float(frame_manifest.get("frame_age_ms", 0.0) or 0.0)

        backend_id = str(provenance.get("backend_id", "") or "")
        backend_generation = _int_or_none(provenance.get("backend_generation"))
        device_generation = _int_or_none(provenance.get("device_generation"))
        window_generation = _int_or_none(provenance.get("window_generation"))
        source_generation = _int_or_none(provenance.get("source_generation"))
        materialization_id = str(provenance.get("materialization_id", "") or "")
        expected_backend_id = str(frame_manifest.get("backend_id", "") or "")
        expected_backend_generation = _manifest_generation(frame_manifest, "backend_generation")
        expected_device_generation = _manifest_generation(frame_manifest, "device_generation")
        expected_window_generation = _manifest_generation(frame_manifest, "window_generation")
        expected_source_generation = _manifest_generation(frame_manifest, "source_generation")
        expected_materialization_id = str(frame_manifest.get("materialization_id", "") or "")
        if not expected_materialization_id:
            metadata = frame_manifest.get("metadata", {})
            if isinstance(metadata, Mapping):
                expected_materialization_id = str(metadata.get("materialization_id", "") or "")

        observation_id = str(envelope.get('observation_id',''))
        source_context = dict((observation_manifest or {}).get('sources',{}).get(str(provenance.get('observer_id','')),{}))
        nonvisual = not frame_id and bool(observation_id)
        context_matches = bool(source_context.get('source_observation_id')
            and provenance.get('observer_type') in {'structured_state_file','structured_state_memory'}
            and materialization_id == (observation_manifest or {}).get('materialization_id')
            and observed_at == source_context.get('observed_at_monotonic')
            and expires_at == source_context.get('expires_at_monotonic')
            and source_context == dict(payload.get('source_metadata',{}).get('structured_state',{})))
        status = ACCEPTED
        reason = "accepted_single_source"
        if not event_id or not (frame_id or observation_id) or not output:
            status, reason = REJECTED, "invalid_evidence"
        elif nonvisual and (not context_matches or observation_id != (observation_manifest or {}).get('observation_id')):
            status, reason = REJECTED, "structured_source_context_mismatch"
        elif (nonvisual and expected_frame_id and coordinate_space == 'window_client'
              and source_context.get('window_hwnd') != int(frame_manifest.get('metadata', {}).get('captured_window_hwnd',0))):
            status, reason = REJECTED, "structured_source_window_identity_mismatch"
        elif (nonvisual and expected_frame_id and coordinate_space in {'window_client','screen'}
              and (source_context.get('coordinate_region') != frame_manifest.get('capture_region')
                   or source_context.get('content_size') != frame_manifest.get('content_size'))):
            status, reason = REJECTED, "structured_source_coordinate_geometry_mismatch"
        elif self.profile.require_frame_match and not nonvisual and frame_id != expected_frame_id:
            status, reason = REJECTED, "frame_id_mismatch"
        elif bool(envelope.get("expired", False)) or float(now_monotonic) > expires_at:
            status, reason = REJECTED, "stale_evidence"
        elif event_age_ms > float(self.profile.max_evidence_age_ms) or (not nonvisual and frame_age_ms > float(self.profile.max_evidence_age_ms)):
            status, reason = REJECTED, "frame_age_exceeded"
        elif coordinate_space != self.profile.required_coordinate_space:
            status, reason = REJECTED, "coordinate_space_mismatch"
        elif reference != self.profile.required_coordinate_reference:
            status, reason = REJECTED, "coordinate_reference_mismatch"
        elif str(envelope.get("scope", "") or "") != self.profile.required_scope:
            status, reason = REJECTED, "scope_mismatch"
        elif str(envelope.get("source_type", "") or "") != self.profile.required_source_type:
            status, reason = REJECTED, "source_type_mismatch"
        elif self.profile.require_generation_match and not nonvisual and expected_materialization_id and materialization_id != expected_materialization_id:
            status, reason = REJECTED, "materialization_id_mismatch"
        elif self.profile.require_generation_match and not nonvisual and source_generation != expected_source_generation:
            status, reason = REJECTED, "source_generation_mismatch"
        elif self.profile.require_generation_match and not nonvisual and backend_id != expected_backend_id:
            status, reason = REJECTED, "backend_id_mismatch"
        elif self.profile.require_generation_match and not nonvisual and backend_generation != expected_backend_generation:
            status, reason = REJECTED, "backend_generation_mismatch"
        elif self.profile.require_generation_match and not nonvisual and device_generation != expected_device_generation:
            status, reason = REJECTED, "device_generation_mismatch"
        elif self.profile.require_generation_match and not nonvisual and window_generation != expected_window_generation:
            status, reason = REJECTED, "window_generation_mismatch"
        elif confidence < self.profile.minimum_confidence:
            status, reason = self.profile.low_confidence_status, "low_confidence_candidate"

        point = payload.get("point", {})
        point = dict(point) if isinstance(point, Mapping) else {}
        box = payload.get("box", {})
        box = dict(box) if isinstance(box, Mapping) else {}
        measurement = payload.get("measurement", {})
        measurement = dict(measurement) if isinstance(measurement, Mapping) else {}
        kind = str(output.get("kind", "") or "")
        role = str(output.get("entity_role", "") or "")
        scene_path = str(output.get("scene_path", "") or "")
        entity_id = str(output.get("entity_id", payload.get("entity_id", event_id)) or event_id)
        class_name = role or scene_path or kind or "evidence"
        resolved_position = None
        if "x" in point and "y" in point:
            resolved_position = {"x": float(point.get("x", 0.0) or 0.0), "y": float(point.get("y", 0.0) or 0.0)}
        resolved_bbox = None
        if all(key in box for key in ("x", "y", "width", "height")):
            try:
                bbox = {
                    "x": float(box.get("x", 0.0) or 0.0),
                    "y": float(box.get("y", 0.0) or 0.0),
                    "width": float(box.get("width", 0.0) or 0.0),
                    "height": float(box.get("height", 0.0) or 0.0),
                }
                if bbox["width"] > 0.0 and bbox["height"] > 0.0:
                    resolved_bbox = bbox
            except (TypeError, ValueError):
                resolved_bbox = None
        position_projection = None
        anchor = str(output.get('position_anchor', 'source'))
        offset_x = float(output.get('position_offset_x', 0))
        offset_y = float(output.get('position_offset_y', 0))
        if kind == 'entity_position' and (anchor != 'source' or offset_x or offset_y):
            detection_position = dict(resolved_position) if resolved_position else None
            anchor_position = detection_position
            if anchor not in ('source', *BBOX_ANCHORS) or not all(math.isfinite(v) for v in (offset_x, offset_y)):
                status, reason = REJECTED, 'position_anchor_invalid'
                anchor_position = None
            elif anchor != 'source':
                if resolved_bbox is None:
                    status, reason = REJECTED, 'position_anchor_bbox_required'
                    anchor_position = None
                else:
                    bx, by = bbox_anchor_xy(resolved_bbox['x'], resolved_bbox['y'],
                        resolved_bbox['x'] + resolved_bbox['width'], resolved_bbox['y'] + resolved_bbox['height'], anchor)
                    anchor_position = {'x': bx, 'y': by}
            resolved_position = ({'x': anchor_position['x'] + offset_x, 'y': anchor_position['y'] + offset_y}
                                 if anchor_position is not None else None)
            position_projection = dict(detection_position=detection_position, anchor=anchor,
                anchor_position=anchor_position, offset={'x': offset_x, 'y': offset_y},
                navigation_position=resolved_position, coordinate_space=coordinate_space)
        scalar_value = float(measurement.get("value")) if "value" in measurement else None
        scalar_unit = str(measurement.get("unit", output.get("measurement_unit", "")) or "")
        presence_value = output.get("present_value", True) if kind == "presence_flag" else None
        text_value = str(payload.get("text", "") or "") if kind == "text_observation" else ""
        text_lines = (
            tuple(str(item) for item in list(payload.get("lines", []) or [])[:256])
            if kind == "text_observation"
            else ()
        )
        text_words = (
            tuple(
                dict(item)
                for item in list(payload.get("words", []) or [])[:256]
                if isinstance(item, Mapping)
            )
            if kind == "text_observation"
            else ()
        )
        text_boxes = (
            tuple(
                dict(item)
                for item in list(payload.get("boxes", []) or [])[:256]
                if isinstance(item, Mapping)
            )
            if kind == "text_observation"
            else ()
        )

        observer_id = str(provenance.get("observer_id", envelope.get("source_node", "")) or "")
        source_op = str(provenance.get("observer_type", envelope.get("source_op", "")) or "")
        source_provenance = {
            "observer_id": observer_id,
            "observer_type": source_op,
        }
        if observation_id and frame_id:
            source_provenance['frame_identity'] = dict(frame_manifest)
        if position_projection is not None:
            source_provenance['position_projection'] = position_projection
        if bool(payload.get("authoritative_negative", False)):
            source_provenance["authoritative_negative"] = True
            source_provenance["negative_observation_reason"] = str(payload.get("reason", "") or "")
        for key in ("model_resource_id", "model_role", "resource_revision"):
            text = str(provenance.get(key, "") or "")
            if text:
                source_provenance[key] = text
        # Instance-level detector class metadata belongs to evidence provenance,
        # not to the author-facing semantic output role.  Keeping it structured
        # allows ModelFusion to detect same-object class disagreement without
        # changing legacy SceneState identity semantics.
        if payload.get("class_id") is not None:
            try:
                source_provenance["class_id"] = int(payload.get("class_id"))
            except (TypeError, ValueError):
                pass
        if payload.get("model_class_id") is not None:
            try:
                source_provenance["model_class_id"] = int(payload.get("model_class_id"))
            except (TypeError, ValueError):
                pass
        class_label = str(payload.get("class_label", "") or "")
        if class_label:
            source_provenance["class_label"] = class_label
        raw_source_metadata = payload.get("source_metadata", {})
        raw_source_metadata = (
            dict(raw_source_metadata)
            if isinstance(raw_source_metadata, Mapping)
            else {}
        )
        if source_op in {"structured_state_file", "structured_state_memory"} and isinstance(raw_source_metadata.get("structured_state"), Mapping):
            source_provenance["structured_state"] = dict(raw_source_metadata["structured_state"])
        for key in (
            "ocr_backend_id",
            "ocr_runtime_contract",
            "ocr_recognition_contract",
            "ocr_match_mode",
        ):
            text = str(raw_source_metadata.get(key, "") or "")
            if text:
                source_provenance[key] = text
        raw_languages = raw_source_metadata.get("ocr_languages", [])
        if isinstance(raw_languages, (list, tuple)):
            source_provenance["ocr_languages"] = [
                str(item) for item in raw_languages if str(item or "").strip()
            ]
        if "ocr_backend_ok" in raw_source_metadata:
            source_provenance["ocr_backend_ok"] = bool(
                raw_source_metadata.get("ocr_backend_ok")
            )
        model_scope = provenance.get("model_scope", {})
        if isinstance(model_scope, Mapping) and model_scope:
            source_provenance["model_scope"] = {str(key): value for key, value in model_scope.items()}
        raw_attrs = payload.get("attributes")
        entity_attributes: dict[str, Any] = {}
        if isinstance(raw_attrs, Mapping):
            for k, v in raw_attrs.items():
                if isinstance(k, str) and k and (
                    type(v) is bool
                    or (type(v) in (int, float) and math.isfinite(v))
                    or (isinstance(v, str) and len(v) <= 128)
                ):
                    entity_attributes[k] = v
        return ResolvedEvidence(
            evidence_id=_stable_evidence_id(event_id or "missing", status, reason),
            frame_id=frame_id,
            observation_id=observation_id,
            observed_at_monotonic=observed_at,
            expires_at_monotonic=expires_at,
            class_name=class_name,
            semantic_role=role,
            entity_id=entity_id,
            output_kind=kind,
            resolved_position=resolved_position,
            scalar_value=scalar_value,
            scalar_unit=scalar_unit,
            presence_value=presence_value,
            scene_path=scene_path,
            coordinate_space=coordinate_space,
            coordinate_reference=reference,
            source_event_ids=(event_id,) if event_id else (),
            source_observer_ids=(observer_id,) if observer_id else (),
            source_types=(source_op,) if source_op else (),
            backend_id=backend_id,
            backend_generation=backend_generation,
            device_generation=device_generation,
            window_generation=window_generation,
            confidence=confidence,
            status=status,
            resolution_reason=reason,
            source_generation=source_generation,
            materialization_id=materialization_id,
            resolved_bbox=resolved_bbox,
            source_provenance=(source_provenance,),
            text_value=text_value,
            text_lines=text_lines,
            text_words=text_words,
            text_boxes=text_boxes,
            entity_attributes=entity_attributes,
        )

    @staticmethod
    def summary(records: Iterable[ResolvedEvidence]) -> dict[str, Any]:
        values = list(records)
        reasons: dict[str, int] = {}
        for item in values:
            reasons[item.resolution_reason] = reasons.get(item.resolution_reason, 0) + 1
        return {
            "contract": EVIDENCE_RESOLUTION_CONTRACT,
            "resolved_count": len(values),
            "accepted_count": sum(item.status == ACCEPTED for item in values),
            "held_count": sum(item.status == HELD for item in values),
            "rejected_count": sum(item.status == REJECTED for item in values),
            "resolution_reasons": reasons,
        }


__all__ = [
    "ACCEPTED",
    "HELD",
    "REJECTED",
    "EVIDENCE_RESOLUTION_CONTRACT",
    "EVIDENCE_RESOLUTION_PROFILE_SCHEMA",
    "RESOLVED_EVIDENCE_SCHEMA",
    "EvidenceResolutionProfile",
    "EvidenceResolver",
    "ResolvedEvidence",
]
