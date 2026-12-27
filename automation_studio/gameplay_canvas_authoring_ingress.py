from __future__ import annotations

"""A0.8 freeze-first Gameplay Live Canvas authoring ingress.

The Live Canvas remains a presentation/interaction surface.  This module accepts
bounded, immutable authoring *candidates* produced from a manually frozen
authoritative frame and revalidates their A0.5/A0.6 provenance before they may be
handed to existing product-owned authoring services.

It deliberately owns no Saved Blueprint writer, Project Asset Index writer,
Runner, RuntimePlan, input, capture, observer runtime, model runtime, or
scheduler.  Durable mutation remains owned by the existing Gameplay I/O /
Saved-Blueprint authoring services.
"""

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from automation_studio.authoritative_visual_coordinates import (
    AuthoritativeVisualCoordinateError,
    VisualGeometryIdentity,
    geometry_identity_from_projection,
)
from automation_studio.authoritative_visual_overlays import OVERLAY_CURRENT


GAMEPLAY_CANVAS_AUTHORING_INGRESS_SCHEMA = "gameplay_canvas_authoring_ingress_a08_v0_1"
GAMEPLAY_CANVAS_AUTHORING_INGRESS_CONTRACT = (
    "manual_freeze_first_bounded_region_or_accepted_resolved_evidence_candidate_"
    "exact_frozen_identity_same_authority_epoch_same_current_geometry_lineage_fail_closed_no_stale_overlay_"
    "delegate_only_to_existing_product_authoring_no_canvas_json_writer_no_auto_authoring_"
    "no_static_detection_coordinate_persistence_no_runner_no_runtimeplan_no_input_v0_1"
)

CANVAS_AUTHORING_REGION = "region"
CANVAS_AUTHORING_ACCEPTED_DETECTION = "accepted_detection"

CANVAS_AUTHORING_OK = "CANVAS_AUTHORING_OK"
CANVAS_AUTHORING_VIEW_NOT_MANUALLY_FROZEN = "CANVAS_AUTHORING_VIEW_NOT_MANUALLY_FROZEN"
CANVAS_AUTHORING_INTERACTION_INVALID = "CANVAS_AUTHORING_INTERACTION_INVALID"
CANVAS_AUTHORING_FROZEN_PROJECTION_INVALID = "CANVAS_AUTHORING_FROZEN_PROJECTION_INVALID"
CANVAS_AUTHORING_CURRENT_PROJECTION_INVALID = "CANVAS_AUTHORING_CURRENT_PROJECTION_INVALID"
CANVAS_AUTHORING_EXACT_FRAME_MISMATCH = "CANVAS_AUTHORING_EXACT_FRAME_MISMATCH"
CANVAS_AUTHORING_GEOMETRY_LINEAGE_STALE = "CANVAS_AUTHORING_GEOMETRY_LINEAGE_STALE"
CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE = "CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE"
CANVAS_AUTHORING_REGION_INVALID = "CANVAS_AUTHORING_REGION_INVALID"
CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED = "CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED"
CANVAS_AUTHORING_OVERLAY_NOT_CURRENT = "CANVAS_AUTHORING_OVERLAY_NOT_CURRENT"
CANVAS_AUTHORING_EVIDENCE_NOT_FOUND = "CANVAS_AUTHORING_EVIDENCE_NOT_FOUND"
CANVAS_AUTHORING_EVIDENCE_INVALID = "CANVAS_AUTHORING_EVIDENCE_INVALID"
CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED = "CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED"
CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID = "CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID"
CANVAS_AUTHORING_TEMPLATE_TOO_LARGE = "CANVAS_AUTHORING_TEMPLATE_TOO_LARGE"


class GameplayCanvasAuthoringIngressError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


@dataclass(frozen=True, slots=True)
class FrozenCanvasAuthoringCandidate:
    kind: str
    geometry_identity: VisualGeometryIdentity
    frame_local_rect: tuple[int, int, int, int] | None = None
    coordinate_rect: tuple[int, int, int, int] | None = None
    normalized_rect: tuple[float, float, float, float] | None = None
    evidence_id: str = ""
    entity_id: str = ""
    semantic_role: str = ""
    class_label: str = ""
    confidence: float = 0.0
    source_observer_ids: tuple[str, ...] = ()
    source_types: tuple[str, ...] = ()
    model_resource_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": GAMEPLAY_CANVAS_AUTHORING_INGRESS_SCHEMA,
            "contract": GAMEPLAY_CANVAS_AUTHORING_INGRESS_CONTRACT,
            "kind": self.kind,
            "geometry_identity": self.geometry_identity.to_dict(),
            "frame_local_rect": list(self.frame_local_rect or ()),
            "coordinate_rect": list(self.coordinate_rect or ()),
            "normalized_rect": list(self.normalized_rect or ()),
            "evidence_id": self.evidence_id,
            "entity_id": self.entity_id,
            "semantic_role": self.semantic_role,
            "class_label": self.class_label,
            "confidence": float(self.confidence),
            "source_observer_ids": list(self.source_observer_ids),
            "source_types": list(self.source_types),
            "model_resource_ids": list(self.model_resource_ids),
            "authoring_committed": False,
            "canvas_resource_authority": False,
            "project_asset_index_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


def _direct_projection(value: Mapping[str, Any] | None) -> dict[str, Any]:
    root = dict(value or {})
    nested = root.get("latest_projection")
    if isinstance(nested, Mapping):
        return dict(nested)
    return root


def _identity_from_projection(
    value: Mapping[str, Any] | None,
    *,
    invalid_code: str,
) -> VisualGeometryIdentity:
    try:
        return geometry_identity_from_projection(_direct_projection(value))
    except (AuthoritativeVisualCoordinateError, TypeError, ValueError) as exc:
        raise GameplayCanvasAuthoringIngressError(invalid_code, str(exc)) from exc


def _identity_from_dict(value: Mapping[str, Any] | None) -> VisualGeometryIdentity:
    raw = dict(value or {})
    try:
        capture_region = tuple(int(item) for item in list(raw.get("capture_region", []) or []))
        content_size = tuple(int(item) for item in list(raw.get("content_size", []) or []))
        if len(capture_region) != 4 or len(content_size) != 2:
            raise ValueError("capture_region/content_size")
        return VisualGeometryIdentity(
            authority_epoch=int(raw.get("authority_epoch", 0) or 0),
            publication_sequence=int(raw.get("publication_sequence", 0) or 0),
            frame_id=str(raw.get("frame_id", "") or "").strip(),
            coordinate_space=str(raw.get("coordinate_space", "") or "").strip(),
            capture_region=capture_region,  # type: ignore[arg-type]
            content_size=content_size,  # type: ignore[arg-type]
            backend_generation=int(raw.get("backend_generation", 0) or 0),
            source_generation=int(raw.get("source_generation", 0) or 0),
            device_generation=int(raw.get("device_generation", 0) or 0),
            window_generation=int(raw.get("window_generation", 0) or 0),
            materialization_id=str(raw.get("materialization_id", "") or ""),
        )
    except (TypeError, ValueError) as exc:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_INTERACTION_INVALID, "geometry_identity"
        ) from exc


def _require_manual_freeze(view_state: str, automatic_freeze: bool) -> None:
    if str(view_state or "").strip().upper() != "FROZEN" or bool(automatic_freeze):
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_VIEW_NOT_MANUALLY_FROZEN
        )


def _require_current_lineage(
    frozen: VisualGeometryIdentity,
    current_visual_projection: Mapping[str, Any] | None,
) -> VisualGeometryIdentity:
    current = _identity_from_projection(
        current_visual_projection,
        invalid_code=CANVAS_AUTHORING_CURRENT_PROJECTION_INVALID,
    )
    # A0.5 geometry lineage intentionally survives ordinary frame advancement,
    # but an A0.1/A0.2 authority handoff is a stronger ownership boundary.
    # A frozen Resident selection must never become authorable after canonical
    # active-run ownership (or a later Resident epoch) has taken over merely
    # because the window/capture geometry happens to be identical.
    if current.authority_epoch != frozen.authority_epoch:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE
        )
    if current.lineage_key != frozen.lineage_key:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_GEOMETRY_LINEAGE_STALE
        )
    return current


def _rect4(value: Any, *, code: str) -> tuple[int, int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise GameplayCanvasAuthoringIngressError(code)
    try:
        rect = tuple(int(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise GameplayCanvasAuthoringIngressError(code) from exc
    if rect[2] <= 0 or rect[3] <= 0:
        raise GameplayCanvasAuthoringIngressError(code)
    return rect  # type: ignore[return-value]


def prepare_frozen_region_candidate(
    *,
    view_state: str,
    automatic_freeze: bool,
    interaction: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    current_visual_projection: Mapping[str, Any],
) -> FrozenCanvasAuthoringCandidate:
    """Validate one A0.5 region as a manual-freeze authoring candidate.

    Ordinary frame/publication advancement is allowed, but the A0.5 geometry
    lineage must still be identical at authoring time.
    """

    _require_manual_freeze(view_state, automatic_freeze)
    item = dict(interaction or {})
    if str(item.get("kind", "") or "") != "region" or item.get("ok") is not True:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_INTERACTION_INVALID
        )

    frozen = _identity_from_projection(
        frozen_visual_projection,
        invalid_code=CANVAS_AUTHORING_FROZEN_PROJECTION_INVALID,
    )
    interaction_identity = _identity_from_dict(
        item.get("geometry_identity")
        if isinstance(item.get("geometry_identity"), Mapping)
        else {}
    )
    if interaction_identity.exact_frame_key != frozen.exact_frame_key:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_EXACT_FRAME_MISMATCH
        )
    _require_current_lineage(frozen, current_visual_projection)

    frame_rect = _rect4(
        item.get("frame_local_rect"), code=CANVAS_AUTHORING_REGION_INVALID
    )
    coordinate_rect = _rect4(
        item.get("coordinate_rect"), code=CANVAS_AUTHORING_REGION_INVALID
    )
    fw, fh = frozen.content_size
    x, y, width, height = frame_rect
    if x < 0 or y < 0 or x + width > fw or y + height > fh:
        raise GameplayCanvasAuthoringIngressError(CANVAS_AUTHORING_REGION_INVALID)
    capture_x, capture_y, _cw, _ch = frozen.capture_region
    expected_coordinate = (capture_x + x, capture_y + y, width, height)
    if coordinate_rect != expected_coordinate:
        raise GameplayCanvasAuthoringIngressError(CANVAS_AUTHORING_REGION_INVALID)

    normalized_raw = item.get("normalized_rect")
    normalized: tuple[float, float, float, float] | None = None
    if isinstance(normalized_raw, (list, tuple)) and len(normalized_raw) == 4:
        try:
            normalized = tuple(float(value) for value in normalized_raw)  # type: ignore[assignment]
        except (TypeError, ValueError):
            normalized = None

    return FrozenCanvasAuthoringCandidate(
        kind=CANVAS_AUTHORING_REGION,
        geometry_identity=frozen,
        frame_local_rect=frame_rect,
        coordinate_rect=coordinate_rect,
        normalized_rect=normalized,
    )


def prepare_frozen_detection_candidate(
    *,
    view_state: str,
    automatic_freeze: bool,
    evidence_id: str,
    overlay_snapshot: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    current_visual_projection: Mapping[str, Any],
) -> FrozenCanvasAuthoringCandidate:
    """Validate one accepted A0.6 CURRENT detection as a semantic target candidate.

    The returned bbox is diagnostic/selection evidence only.  It must not be
    persisted as a static ActionTarget coordinate; target authoring must re-resolve
    through an existing dynamic typed target bridge at runtime.
    """

    _require_manual_freeze(view_state, automatic_freeze)
    frozen = _identity_from_projection(
        frozen_visual_projection,
        invalid_code=CANVAS_AUTHORING_FROZEN_PROJECTION_INVALID,
    )
    _require_current_lineage(frozen, current_visual_projection)

    root = dict(overlay_snapshot or {})
    overlay_raw = root.get("overlay")
    overlay = dict(overlay_raw) if isinstance(overlay_raw, Mapping) else {}
    if (
        overlay.get("ok") is not True
        or str(overlay.get("state", "") or "") != OVERLAY_CURRENT
        or int(overlay.get("authority_epoch", 0) or 0) != frozen.authority_epoch
        or int(overlay.get("publication_sequence", 0) or 0)
        != frozen.publication_sequence
        or str(overlay.get("visual_frame_id", "") or "") != frozen.frame_id
        or str(overlay.get("coordinate_space", "") or "")
        != frozen.coordinate_space
    ):
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_OVERLAY_NOT_CURRENT
        )

    exact_evidence_id = str(evidence_id or "").strip()
    if not exact_evidence_id:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_EVIDENCE_NOT_FOUND
        )
    items = [
        dict(item)
        for item in list(overlay.get("overlays", []) or [])
        if isinstance(item, Mapping)
    ]
    selected = next(
        (
            item
            for item in items
            if str(item.get("evidence_id", "") or "") == exact_evidence_id
        ),
        None,
    )
    if selected is None:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_EVIDENCE_NOT_FOUND
        )
    if (
        str(selected.get("state", "") or "") != OVERLAY_CURRENT
        or str(selected.get("source_frame_id", "") or "") != frozen.frame_id
    ):
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_EVIDENCE_INVALID
        )
    coordinate_rect = _rect4(
        selected.get("coordinate_rect"), code=CANVAS_AUTHORING_EVIDENCE_INVALID
    )

    return FrozenCanvasAuthoringCandidate(
        kind=CANVAS_AUTHORING_ACCEPTED_DETECTION,
        geometry_identity=frozen,
        coordinate_rect=coordinate_rect,
        evidence_id=exact_evidence_id,
        entity_id=str(selected.get("entity_id", "") or ""),
        semantic_role=str(selected.get("semantic_role", "") or ""),
        class_label=str(selected.get("class_label", "") or ""),
        confidence=max(0.0, min(1.0, float(selected.get("confidence", 0.0) or 0.0))),
        source_observer_ids=tuple(
            str(item) for item in list(selected.get("source_observer_ids", []) or [])
        ),
        source_types=tuple(
            str(item) for item in list(selected.get("source_types", []) or [])
        ),
        model_resource_ids=tuple(
            str(item) for item in list(selected.get("model_resource_ids", []) or [])
        ),
    )


def meter_authoring_request_from_region(
    candidate: FrozenCanvasAuthoringCandidate,
    *,
    human_confirmed: bool,
    provider_id: str,
    measurement_key: str,
    target_rgb: Sequence[int],
    tolerance: int,
    source_blueprint_path: str | None = None,
) -> dict[str, Any]:
    """Translate a validated frozen region into the existing meter product request."""

    if not human_confirmed:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED
        )
    if candidate.kind != CANVAS_AUTHORING_REGION or candidate.frame_local_rect is None:
        raise GameplayCanvasAuthoringIngressError(CANVAS_AUTHORING_REGION_INVALID)
    if candidate.geometry_identity.coordinate_space != "window_client":
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED,
            candidate.geometry_identity.coordinate_space,
        )
    x, y, width, height = candidate.frame_local_rect
    result = {
        "provider_id": str(provider_id or ""),
        "measurement_key": str(measurement_key or ""),
        "target_rgb": [int(item) for item in target_rgb],
        "tolerance": int(tolerance),
        # UnifiedPerception observers consume frame-local pixels, not canonical
        # capture-space coordinates.  This is intentionally NOT coordinate_rect.
        "sample_region": {
            "x": int(x),
            "y": int(y),
            "width": int(width),
            "height": int(height),
        },
    }
    if source_blueprint_path:
        result["source_blueprint_path"] = str(source_blueprint_path)
    return result


def extract_rgb_patch_from_frozen_frame(
    candidate: FrozenCanvasAuthoringCandidate,
    *,
    frame_buffer: bytes | bytearray | memoryview,
    frame_width: int,
    frame_height: int,
    frame_stride: int,
    pixel_format: str = "RGB",
    max_dimension: int = 64,
) -> list[list[list[int]]]:
    """Copy one bounded RGB template patch from the already-owned frozen frame.

    No capture is performed here.  Oversized selections fail closed rather than
    being silently resized, because resizing would change authoring semantics.
    """

    if candidate.kind != CANVAS_AUTHORING_REGION or candidate.frame_local_rect is None:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID
        )
    if str(pixel_format or "").upper() != "RGB":
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID
        )
    width = int(frame_width)
    height = int(frame_height)
    stride = int(frame_stride)
    if width <= 0 or height <= 0 or stride < width * 3:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID
        )
    x, y, patch_width, patch_height = candidate.frame_local_rect
    if (
        patch_width > int(max_dimension)
        or patch_height > int(max_dimension)
        or x < 0
        or y < 0
        or x + patch_width > width
        or y + patch_height > height
    ):
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_TEMPLATE_TOO_LARGE
            if patch_width > int(max_dimension) or patch_height > int(max_dimension)
            else CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID
        )
    view = memoryview(frame_buffer)
    if len(view) < stride * height:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID
        )

    rows: list[list[list[int]]] = []
    for row_index in range(y, y + patch_height):
        row: list[list[int]] = []
        row_start = row_index * stride
        for column_index in range(x, x + patch_width):
            offset = row_start + column_index * 3
            row.append(
                [
                    int(view[offset]),
                    int(view[offset + 1]),
                    int(view[offset + 2]),
                ]
            )
        rows.append(row)
    return rows


def patch_template_authoring_request_from_region(
    candidate: FrozenCanvasAuthoringCandidate,
    *,
    human_confirmed: bool,
    provider_id: str,
    template_key: str,
    template_rgb: Sequence[Sequence[Sequence[int]]],
    minimum_similarity: float = 0.98,
    anchor_tolerance: int = 24,
    source_blueprint_path: str | None = None,
    search_region: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Translate a validated region into the generic rgb_patch_template authoring request."""

    if not human_confirmed:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED
        )
    if candidate.kind != CANVAS_AUTHORING_REGION:
        raise GameplayCanvasAuthoringIngressError(CANVAS_AUTHORING_REGION_INVALID)
    if candidate.geometry_identity.coordinate_space != "window_client":
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED,
            candidate.geometry_identity.coordinate_space,
        )
    result: dict[str, Any] = {
        "provider_id": str(provider_id or ""),
        "template_key": str(template_key or ""),
        "template_rgb": [
            [[int(channel) for channel in pixel] for pixel in row]
            for row in template_rgb
        ],
        "minimum_similarity": float(minimum_similarity),
        "anchor_tolerance": int(anchor_tolerance),
    }
    if source_blueprint_path:
        result["source_blueprint_path"] = str(source_blueprint_path)
    if search_region is not None:
        result["search_region"] = dict(search_region)
    return result


def dynamic_target_authoring_intent_from_detection(
    candidate: FrozenCanvasAuthoringCandidate,
    *,
    human_confirmed: bool,
) -> dict[str, Any]:
    """Project accepted evidence into a dynamic target-authoring intent.

    A current bbox is evidence for what the human selected, not a durable target
    coordinate.  The durable Blueprint must use one of the existing typed dynamic
    bridges and reacquire/re-resolve geometry at runtime.
    """

    if not human_confirmed:
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED
        )
    if (
        candidate.kind != CANVAS_AUTHORING_ACCEPTED_DETECTION
        or not candidate.evidence_id
    ):
        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_EVIDENCE_INVALID
        )
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_INGRESS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_INGRESS_CONTRACT,
        "kind": "dynamic_action_target_semantics",
        "selected_evidence_id": candidate.evidence_id,
        "entity_id": candidate.entity_id,
        "semantic_role": candidate.semantic_role,
        "class_label": candidate.class_label,
        "source_observer_ids": list(candidate.source_observer_ids),
        "source_types": list(candidate.source_types),
        "model_resource_ids": list(candidate.model_resource_ids),
        "allowed_runtime_bridges": [
            "target.from_structured_geometry",
            "target.from_recognition",
        ],
        "static_bbox_persisted": False,
        "static_point_persisted": False,
        "requires_runtime_fresh_evidence": True,
        "saved_blueprint_authority_required": True,
        "authoring_committed": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
    }


def gameplay_canvas_authoring_ingress_authority_facts() -> dict[str, Any]:
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_INGRESS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_INGRESS_CONTRACT,
        "manual_freeze_required": True,
        "automatic_freeze_authoring_admitted": False,
        "same_authority_epoch_required": True,
        "same_current_geometry_lineage_required": True,
        "stale_overlay_authoring_admitted": False,
        "accepted_resolved_evidence_only": True,
        "meter_uses_frame_local_roi": True,
        "template_uses_frozen_owned_pixels_only": True,
        "detection_bbox_persisted_as_action_target": False,
        "durable_authority": "Saved Blueprint v2 / existing product authoring service",
        "canvas_json_writer": False,
        "automatic_authoring": False,
        "project_asset_index_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


__all__ = [
    "GAMEPLAY_CANVAS_AUTHORING_INGRESS_SCHEMA",
    "GAMEPLAY_CANVAS_AUTHORING_INGRESS_CONTRACT",
    "CANVAS_AUTHORING_REGION",
    "CANVAS_AUTHORING_ACCEPTED_DETECTION",
    "CANVAS_AUTHORING_OK",
    "CANVAS_AUTHORING_VIEW_NOT_MANUALLY_FROZEN",
    "CANVAS_AUTHORING_INTERACTION_INVALID",
    "CANVAS_AUTHORING_FROZEN_PROJECTION_INVALID",
    "CANVAS_AUTHORING_CURRENT_PROJECTION_INVALID",
    "CANVAS_AUTHORING_EXACT_FRAME_MISMATCH",
    "CANVAS_AUTHORING_GEOMETRY_LINEAGE_STALE",
    "CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE",
    "CANVAS_AUTHORING_REGION_INVALID",
    "CANVAS_AUTHORING_COORDINATE_SPACE_UNSUPPORTED",
    "CANVAS_AUTHORING_OVERLAY_NOT_CURRENT",
    "CANVAS_AUTHORING_EVIDENCE_NOT_FOUND",
    "CANVAS_AUTHORING_EVIDENCE_INVALID",
    "CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED",
    "CANVAS_AUTHORING_TEMPLATE_PIXELS_INVALID",
    "CANVAS_AUTHORING_TEMPLATE_TOO_LARGE",
    "GameplayCanvasAuthoringIngressError",
    "FrozenCanvasAuthoringCandidate",
    "prepare_frozen_region_candidate",
    "prepare_frozen_detection_candidate",
    "meter_authoring_request_from_region",
    "extract_rgb_patch_from_frozen_frame",
    "patch_template_authoring_request_from_region",
    "dynamic_target_authoring_intent_from_detection",
    "gameplay_canvas_authoring_ingress_authority_facts",
]
