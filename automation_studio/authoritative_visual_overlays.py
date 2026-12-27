from __future__ import annotations

"""A0.6 SceneState/detection overlays for the authoritative Live Canvas.

Only accepted ResolvedEvidence records from the canonical SceneState are
eligible. Raw DetectionBus events are diagnostic provenance and are never
projected directly as product-current overlays.

The projector revalidates SceneState frame/generation/materialization identity
against the current authoritative visual projection. Exact-frame evidence is
CURRENT. Same-lineage evidence from an older frame may be returned only as
explicit STALE geometry. Lineage mismatch fails closed with no boxes.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from automation_studio.authoritative_visual_coordinates import (
    AuthoritativeVisualCoordinateError,
    VisualGeometryIdentity,
    geometry_identity_from_projection,
)


AUTHORITATIVE_VISUAL_OVERLAY_SCHEMA = "authoritative_visual_overlay_projection_v0_1"
AUTHORITATIVE_VISUAL_OVERLAY_CONTRACT = (
    "accepted_resolved_evidence_only_exact_current_or_explicit_stale_same_lineage_"
    "no_raw_detection_event_authority_no_capture_no_runner_no_runtimeplan_no_input_"
    "no_authoring_v0_1"
)

OVERLAY_CURRENT = "CURRENT"
OVERLAY_STALE = "STALE"
OVERLAY_NO_SCENE = "NO_SCENE"
OVERLAY_LINEAGE_MISMATCH = "LINEAGE_MISMATCH"
OVERLAY_SCENE_INVALID = "SCENE_INVALID"


@dataclass(frozen=True, slots=True)
class VisualDetectionOverlay:
    evidence_id: str
    entity_id: str
    semantic_role: str
    class_label: str
    confidence: float
    coordinate_rect: tuple[int, int, int, int]
    state: str
    source_frame_id: str
    source_observer_ids: tuple[str, ...]
    source_types: tuple[str, ...]
    model_resource_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "entity_id": self.entity_id,
            "semantic_role": self.semantic_role,
            "class_label": self.class_label,
            "confidence": float(self.confidence),
            "coordinate_rect": list(self.coordinate_rect),
            "state": self.state,
            "source_frame_id": self.source_frame_id,
            "source_observer_ids": list(self.source_observer_ids),
            "source_types": list(self.source_types),
            "model_resource_ids": list(self.model_resource_ids),
            "authoring_committed": False,
            "input_dispatched": False,
        }


@dataclass(frozen=True, slots=True)
class VisualOverlayProjection:
    ok: bool
    reason: str
    state: str
    authority_epoch: int
    publication_sequence: int
    visual_frame_id: str
    scene_frame_id: str
    coordinate_space: str
    overlays: tuple[VisualDetectionOverlay, ...]
    scene_observed_at_ms: int = 0
    scene_expires_at_ms: int = 0
    scene_fresh: bool = False
    temporal_scene: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_OVERLAY_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_OVERLAY_CONTRACT,
            "ok": bool(self.ok),
            "reason": self.reason,
            "state": self.state,
            "authority_epoch": int(self.authority_epoch),
            "publication_sequence": int(self.publication_sequence),
            "visual_frame_id": self.visual_frame_id,
            "scene_frame_id": self.scene_frame_id,
            "coordinate_space": self.coordinate_space,
            "overlay_count": len(self.overlays),
            "overlays": [item.to_dict() for item in self.overlays],
            "scene_observed_at_ms": int(self.scene_observed_at_ms),
            "scene_expires_at_ms": int(self.scene_expires_at_ms),
            "scene_fresh": bool(self.scene_fresh),
            "temporal_scene": deepcopy(self.temporal_scene),
            "raw_detection_event_projection_authority": False,
            "accepted_resolved_evidence_only": True,
            "authoring_authority": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


def _scene_manifest(scene: Mapping[str, Any]) -> dict[str, Any]:
    perception_raw = scene.get("perception")
    perception = dict(perception_raw) if isinstance(perception_raw, Mapping) else {}
    manifest_raw = perception.get("frame_manifest")
    return dict(manifest_raw) if isinstance(manifest_raw, Mapping) else {}


def _scene_lineage_key(
    scene: Mapping[str, Any],
    manifest: Mapping[str, Any],
) -> tuple[Any, ...]:
    coordinate_space = str(
        manifest.get("coordinate_space", scene.get("coordinate_space", "")) or ""
    )
    capture_region = tuple(int(v) for v in list(manifest.get("capture_region", []) or []))
    content_size = tuple(int(v) for v in list(manifest.get("content_size", []) or []))
    return (
        coordinate_space,
        capture_region,
        content_size,
        int(manifest.get("backend_generation", 0) or 0),
        int(manifest.get("source_generation", 0) or 0),
        int(manifest.get("device_generation", 0) or 0),
        int(manifest.get("window_generation", 0) or 0),
        str(manifest.get("materialization_id", "") or ""),
    )


def _bbox_to_coordinate_rect(
    bbox: Mapping[str, Any],
    *,
    identity: VisualGeometryIdentity,
) -> tuple[int, int, int, int] | None:
    """Validate one ResolvedEvidence bbox in its declared canonical space.

    EvidenceResolver records geometry *after* UnifiedPerception projects it into
    the SceneState coordinate_space. In particular, screen-space ROI detections
    already include the capture-region origin. Adding that origin again here
    would double-offset overlays.
    """

    try:
        x = float(bbox.get("x", 0.0))
        y = float(bbox.get("y", 0.0))
        width = float(bbox.get("width", 0.0))
        height = float(bbox.get("height", 0.0))
    except (TypeError, ValueError):
        return None
    if width <= 0.0 or height <= 0.0:
        return None

    capture_left, capture_top, capture_width, capture_height = identity.capture_region
    left = max(capture_left, min(capture_left + capture_width, int(x)))
    top = max(capture_top, min(capture_top + capture_height, int(y)))
    right = max(
        capture_left,
        min(capture_left + capture_width, int(round(x + width))),
    )
    bottom = max(
        capture_top,
        min(capture_top + capture_height, int(round(y + height))),
    )
    if right <= left or bottom <= top:
        return None
    return (left, top, right - left, bottom - top)


def _class_label(record: Mapping[str, Any]) -> str:
    provenance_raw = record.get("source_provenance")
    provenance = (
        list(provenance_raw)
        if isinstance(provenance_raw, (list, tuple))
        else []
    )
    for item in provenance:
        if not isinstance(item, Mapping):
            continue
        label = str(item.get("class_label", "") or "").strip()
        if label:
            return label
    return (
        str(record.get("entity_id", "") or "").strip()
        or str(record.get("semantic_role", "") or "").strip()
        or str(record.get("class_name", "") or "").strip()
        or "detection"
    )


def _model_resource_ids(record: Mapping[str, Any]) -> tuple[str, ...]:
    values: set[str] = set()
    provenance_raw = record.get("source_provenance")
    if isinstance(provenance_raw, (list, tuple)):
        for item in provenance_raw:
            if not isinstance(item, Mapping):
                continue
            value = str(item.get("model_resource_id", "") or "").strip()
            if value:
                values.add(value)
    return tuple(sorted(values))


def project_scene_state_overlays(
    *,
    visual_projection: Mapping[str, Any] | None,
    scene_state: Mapping[str, Any] | None,
    allow_stale_same_lineage: bool = True,
    now_ms: int | None = None,
) -> VisualOverlayProjection:
    visual = dict(visual_projection or {})
    scene = dict(scene_state or {})
    if not visual or not scene:
        return VisualOverlayProjection(
            False, OVERLAY_NO_SCENE, OVERLAY_NO_SCENE,
            int(visual.get("authority_epoch", 0) or 0),
            int(visual.get("publication_sequence", 0) or 0),
            str(dict(visual.get("frame", {}) or {}).get("frame_id", "") or ""),
            str(scene.get("frame_id", "") or ""),
            str(scene.get("coordinate_space", "") or ""),
            (),
        )

    try:
        identity = geometry_identity_from_projection(visual)
    except AuthoritativeVisualCoordinateError:
        return VisualOverlayProjection(
            False, OVERLAY_SCENE_INVALID, OVERLAY_SCENE_INVALID,
            int(visual.get("authority_epoch", 0) or 0),
            int(visual.get("publication_sequence", 0) or 0),
            str(dict(visual.get("frame", {}) or {}).get("frame_id", "") or ""),
            str(scene.get("frame_id", "") or ""),
            str(scene.get("coordinate_space", "") or ""),
            (),
        )

    manifest = _scene_manifest(scene)
    scene_frame_id = str(scene.get("frame_id", manifest.get("frame_id", "")) or "")
    visual_frame_id = identity.frame_id
    scene_lineage = _scene_lineage_key(scene, manifest)
    exact_frame = bool(scene_frame_id and scene_frame_id == visual_frame_id)
    same_lineage = scene_lineage == identity.lineage_key
    scene_fresh = bool(scene.get("fresh", False))
    expires_at_ms = int(scene.get("expires_at_ms", 0) or 0)
    expired = bool(
        now_ms is not None
        and expires_at_ms > 0
        and int(now_ms) > expires_at_ms
    )
    exact_current = exact_frame and scene_fresh and not expired
    if not same_lineage:
        return VisualOverlayProjection(
            False, OVERLAY_LINEAGE_MISMATCH, OVERLAY_LINEAGE_MISMATCH,
            identity.authority_epoch,
            identity.publication_sequence,
            visual_frame_id,
            scene_frame_id,
            identity.coordinate_space,
            (),
            int(scene.get("observed_at_ms", 0) or 0),
            int(scene.get("expires_at_ms", 0) or 0),
            bool(scene.get("fresh", False)),
        )

    if not exact_current and not allow_stale_same_lineage:
        return VisualOverlayProjection(
            False, OVERLAY_LINEAGE_MISMATCH, OVERLAY_LINEAGE_MISMATCH,
            identity.authority_epoch,
            identity.publication_sequence,
            visual_frame_id,
            scene_frame_id,
            identity.coordinate_space,
            (),
            int(scene.get("observed_at_ms", 0) or 0),
            int(scene.get("expires_at_ms", 0) or 0),
            bool(scene.get("fresh", False)),
        )

    overlay_state = OVERLAY_CURRENT if exact_current else OVERLAY_STALE
    perception_raw = scene.get("perception")
    perception = dict(perception_raw) if isinstance(perception_raw, Mapping) else {}
    records_raw = perception.get("resolved_evidence")
    records: Sequence[Any] = (
        list(records_raw) if isinstance(records_raw, (list, tuple)) else []
    )
    overlays: list[VisualDetectionOverlay] = []
    for raw in records:
        if not isinstance(raw, Mapping):
            continue
        record = dict(raw)
        if str(record.get("status", "") or "").lower() != "accepted":
            continue
        if str(record.get("output_kind", "") or "") != "entity_position":
            continue
        if str(record.get("frame_id", "") or "") != scene_frame_id:
            continue
        if str(record.get("coordinate_space", "") or "") != identity.coordinate_space:
            continue
        bbox_raw = record.get("resolved_bbox")
        if not isinstance(bbox_raw, Mapping):
            continue
        coordinate_rect = _bbox_to_coordinate_rect(bbox_raw, identity=identity)
        if coordinate_rect is None:
            continue
        overlays.append(
            VisualDetectionOverlay(
                evidence_id=str(record.get("evidence_id", "") or ""),
                entity_id=str(record.get("entity_id", "") or ""),
                semantic_role=str(record.get("semantic_role", "") or ""),
                class_label=_class_label(record),
                confidence=max(0.0, min(1.0, float(record.get("confidence", 0.0) or 0.0))),
                coordinate_rect=coordinate_rect,
                state=overlay_state,
                source_frame_id=scene_frame_id,
                source_observer_ids=tuple(
                    str(item)
                    for item in list(record.get("source_observer_ids", []) or [])
                    if str(item)
                ),
                source_types=tuple(
                    str(item)
                    for item in list(record.get("source_types", []) or [])
                    if str(item)
                ),
                model_resource_ids=_model_resource_ids(record),
            )
        )

    overlays.sort(
        key=lambda item: (
            item.state != OVERLAY_CURRENT,
            item.semantic_role,
            item.class_label,
            item.entity_id,
            item.evidence_id,
        )
    )
    temporal_raw = scene.get("temporal_scene", {})
    temporal = dict(temporal_raw) if isinstance(temporal_raw, Mapping) else {}
    source = temporal.get("source_identity", {})
    if (not temporal.get("ok") or str(temporal.get("frame_id", "")) != scene_frame_id
            or temporal.get("observed_at_ms") != scene.get("observed_at_ms")
            or not isinstance(source, Mapping)
            or any(source.get(key) != manifest.get(key) for key in (
                "materialization_id", "source_generation", "backend_generation",
                "device_generation", "window_generation", "coordinate_space"))):
        temporal = {}
    return VisualOverlayProjection(
        True,
        OVERLAY_CURRENT if exact_current else OVERLAY_STALE,
        overlay_state,
        identity.authority_epoch,
        identity.publication_sequence,
        visual_frame_id,
        scene_frame_id,
        identity.coordinate_space,
        tuple(overlays),
        int(scene.get("observed_at_ms", 0) or 0),
        int(scene.get("expires_at_ms", 0) or 0),
        bool(scene.get("fresh", False)),
        deepcopy(temporal),
    )


def authoritative_visual_overlay_authority_facts() -> dict[str, Any]:
    return {
        "schema": AUTHORITATIVE_VISUAL_OVERLAY_SCHEMA,
        "contract": AUTHORITATIVE_VISUAL_OVERLAY_CONTRACT,
        "accepted_resolved_evidence_only": True,
        "raw_detection_event_projection_authority": False,
        "exact_current_requires_frame_identity": True,
        "stale_requires_same_geometry_lineage": True,
        "authoring_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


__all__ = [
    "AUTHORITATIVE_VISUAL_OVERLAY_SCHEMA",
    "AUTHORITATIVE_VISUAL_OVERLAY_CONTRACT",
    "OVERLAY_CURRENT",
    "OVERLAY_STALE",
    "OVERLAY_NO_SCENE",
    "OVERLAY_LINEAGE_MISMATCH",
    "OVERLAY_SCENE_INVALID",
    "VisualDetectionOverlay",
    "VisualOverlayProjection",
    "project_scene_state_overlays",
    "authoritative_visual_overlay_authority_facts",
]
