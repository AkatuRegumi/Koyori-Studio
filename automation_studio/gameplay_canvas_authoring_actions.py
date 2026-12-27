from __future__ import annotations

"""A0.9 thin Qt-facing orchestration for freeze-first Canvas authoring.

This module owns no durable writer.  It takes one already-frozen A0.8
interaction, re-reads current authoritative visual metadata at the explicit
human commit boundary, lets A0.8 fail closed on stale provenance, and delegates
exactly one mutation to the existing Gameplay I/O product authoring surface.

Qt/Canvas therefore remains a presentation/intent surface; Saved Blueprint v2
and the existing Gameplay I/O service remain the durable authority.
"""

from typing import Any, Mapping, Protocol, Sequence

from automation_studio.gameplay_canvas_authoring_ingress import (
    dynamic_target_authoring_intent_from_detection,
    extract_rgb_patch_from_frozen_frame,
    meter_authoring_request_from_region,
    patch_template_authoring_request_from_region,
    prepare_frozen_detection_candidate,
    prepare_frozen_region_candidate,
)


GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA = (
    "gameplay_canvas_freeze_first_authoring_actions_a09_v0_1"
)
GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT = (
    "explicit_human_commit_revalidate_current_visual_then_delegate_once_to_existing_"
    "gameplay_io_product_authoring_no_canvas_writer_no_capture_no_runner_no_runtimeplan_"
    "no_input_no_scheduler_no_automatic_authoring_no_static_actiontarget_geometry_v0_1"
)


class CanvasAuthoringProductController(Protocol):
    def authoritative_visual_snapshot(self) -> Mapping[str, Any]:
        ...

    def author_gameplay_meter_observation_profile(
        self,
        *,
        provider_id: str,
        measurement_key: str,
        target_rgb: Sequence[int],
        tolerance: int,
        sample_region: Mapping[str, Any],
        source_blueprint_path: str | None = None,
    ) -> Mapping[str, Any]:
        ...

    def author_gameplay_meter_observation_layer(
        self,
        *,
        provider_id: str,
        measurement_key: str,
        target_rgb: Sequence[int],
        tolerance: int,
        sample_region: Mapping[str, Any],
        source_blueprint_path: str | None = None,
    ) -> Mapping[str, Any]:
        ...

    def author_gameplay_patch_template_observation_layer(
        self,
        *,
        provider_id: str,
        template_key: str,
        template_rgb: Sequence[Sequence[Sequence[int]]],
        minimum_similarity: float = 0.98,
        anchor_tolerance: int = 24,
        search_region: Mapping[str, Any] | None = None,
        source_blueprint_path: str | None = None,
        entity_role: str = "target",
    ) -> Mapping[str, Any]:
        ...

    def author_gameplay_patch_template_observation_profile(
        self,
        *,
        provider_id: str,
        template_key: str,
        template_rgb: Sequence[Sequence[Sequence[int]]],
        minimum_similarity: float = 0.98,
        anchor_tolerance: int = 24,
        search_region: Mapping[str, Any] | None = None,
        source_blueprint_path: str | None = None,
    ) -> Mapping[str, Any]:
        ...

    def author_gameplay_dynamic_scene_entity_target(
        self,
        *,
        source_blueprint_path: str,
        entity_id: str,
        entity_role: str,
        source_observer_ids: Sequence[str] = (),
    ) -> Mapping[str, Any]:
        ...

    def add_gameplay_detection_hard_sample(
        self,
        *,
        frame_buffer: bytes | bytearray | memoryview,
        frame_width: int,
        frame_height: int,
        frame_stride: int,
        pixel_format: str,
        reason: str,
        visual_provenance: Mapping[str, Any],
        selected_detection: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        ...


def _current_visual_projection(
    controller: CanvasAuthoringProductController,
) -> dict[str, Any]:
    """Read current product visual metadata without capture/observe side effects."""

    return dict(controller.authoritative_visual_snapshot() or {})


def commit_frozen_region_meter_authoring(
    controller: CanvasAuthoringProductController,
    *,
    view_state: str,
    automatic_freeze: bool,
    interaction: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    human_confirmed: bool,
    provider_id: str,
    measurement_key: str,
    target_rgb: Sequence[int],
    tolerance: int,
    source_blueprint_path: str | None = None,
) -> dict[str, Any]:
    """Revalidate one frozen region and delegate one Meter product mutation."""

    current = _current_visual_projection(controller)
    candidate = prepare_frozen_region_candidate(
        view_state=view_state,
        automatic_freeze=automatic_freeze,
        interaction=interaction,
        frozen_visual_projection=frozen_visual_projection,
        current_visual_projection=current,
    )
    request = meter_authoring_request_from_region(
        candidate,
        human_confirmed=human_confirmed,
        provider_id=provider_id,
        measurement_key=measurement_key,
        target_rgb=target_rgb,
        tolerance=tolerance,
        source_blueprint_path=source_blueprint_path,
    )
    product_result = dict(
        controller.author_gameplay_meter_observation_profile(**request) or {}
    )
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "kind": "meter",
        "candidate": candidate.to_dict(),
        "request": dict(request),
        "product_result": product_result,
        "explicit_human_commit": True,
        "delegated_product_mutation_count": 1,
        "canvas_writer_authority": False,
        "project_asset_index_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


def commit_frozen_region_meter_layer_authoring(
    controller: CanvasAuthoringProductController,
    *,
    view_state: str,
    automatic_freeze: bool,
    interaction: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    human_confirmed: bool,
    provider_id: str,
    measurement_key: str,
    target_rgb: Sequence[int],
    tolerance: int,
    source_blueprint_path: str | None = None,
) -> dict[str, Any]:
    """Revalidate one frozen region and upsert one Project Meter layer."""

    current = _current_visual_projection(controller)
    candidate = prepare_frozen_region_candidate(
        view_state=view_state,
        automatic_freeze=automatic_freeze,
        interaction=interaction,
        frozen_visual_projection=frozen_visual_projection,
        current_visual_projection=current,
    )
    request = meter_authoring_request_from_region(
        candidate,
        human_confirmed=human_confirmed,
        provider_id=provider_id,
        measurement_key=measurement_key,
        target_rgb=target_rgb,
        tolerance=tolerance,
        source_blueprint_path=source_blueprint_path,
    )
    product_result = dict(
        controller.author_gameplay_meter_observation_layer(**request) or {}
    )
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "kind": "meter_layer",
        "candidate": candidate.to_dict(),
        "request": dict(request),
        "product_result": product_result,
        "explicit_human_commit": True,
        "delegated_product_mutation_count": 1,
        "canvas_writer_authority": False,
        "project_layer_product_delegated": True,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


def commit_frozen_region_patch_template_authoring(
    controller: CanvasAuthoringProductController,
    *,
    view_state: str,
    automatic_freeze: bool,
    interaction: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    frame_buffer: bytes | bytearray | memoryview,
    frame_width: int,
    frame_height: int,
    frame_stride: int,
    pixel_format: str,
    human_confirmed: bool,
    provider_id: str,
    template_key: str,
    minimum_similarity: float = 0.98,
    anchor_tolerance: int = 24,
    source_blueprint_path: str | None = None,
    search_region: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Copy one bounded frozen patch and delegate one Template product mutation."""

    current = _current_visual_projection(controller)
    candidate = prepare_frozen_region_candidate(
        view_state=view_state,
        automatic_freeze=automatic_freeze,
        interaction=interaction,
        frozen_visual_projection=frozen_visual_projection,
        current_visual_projection=current,
    )
    patch = extract_rgb_patch_from_frozen_frame(
        candidate,
        frame_buffer=frame_buffer,
        frame_width=frame_width,
        frame_height=frame_height,
        frame_stride=frame_stride,
        pixel_format=pixel_format,
    )
    request = patch_template_authoring_request_from_region(
        candidate,
        human_confirmed=human_confirmed,
        provider_id=provider_id,
        template_key=template_key,
        template_rgb=patch,
        minimum_similarity=minimum_similarity,
        anchor_tolerance=anchor_tolerance,
        source_blueprint_path=source_blueprint_path,
        search_region=search_region,
    )
    product_result = dict(
        controller.author_gameplay_patch_template_observation_profile(**request) or {}
    )
    patch_height = len(patch)
    patch_width = len(patch[0]) if patch else 0
    request_projection = {
        key: value
        for key, value in request.items()
        if key != "template_rgb"
    }
    request_projection["template_size"] = [patch_width, patch_height]
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "kind": "patch_template",
        "candidate": candidate.to_dict(),
        "request": request_projection,
        "product_result": product_result,
        "explicit_human_commit": True,
        "frozen_patch_copied_from_existing_buffer": True,
        "raw_template_pixels_returned": False,
        "delegated_product_mutation_count": 1,
        "canvas_writer_authority": False,
        "project_asset_index_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }



def commit_frozen_region_patch_template_layer_authoring(
    controller: CanvasAuthoringProductController,
    *,
    view_state: str,
    automatic_freeze: bool,
    interaction: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    frame_buffer: bytes | bytearray | memoryview,
    frame_width: int,
    frame_height: int,
    frame_stride: int,
    pixel_format: str,
    human_confirmed: bool,
    provider_id: str,
    template_key: str,
    minimum_similarity: float = 0.98,
    anchor_tolerance: int = 24,
    source_blueprint_path: str | None = None,
    search_region: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Copy one bounded frozen patch and upsert one Project Template layer."""

    current = _current_visual_projection(controller)
    candidate = prepare_frozen_region_candidate(
        view_state=view_state,
        automatic_freeze=automatic_freeze,
        interaction=interaction,
        frozen_visual_projection=frozen_visual_projection,
        current_visual_projection=current,
    )
    patch = extract_rgb_patch_from_frozen_frame(
        candidate,
        frame_buffer=frame_buffer,
        frame_width=frame_width,
        frame_height=frame_height,
        frame_stride=frame_stride,
        pixel_format=pixel_format,
    )
    request = patch_template_authoring_request_from_region(
        candidate,
        human_confirmed=human_confirmed,
        provider_id=provider_id,
        template_key=template_key,
        template_rgb=patch,
        minimum_similarity=minimum_similarity,
        anchor_tolerance=anchor_tolerance,
        source_blueprint_path=source_blueprint_path,
        search_region=search_region,
    )
    product_result = dict(
        controller.author_gameplay_patch_template_observation_layer(**request) or {}
    )
    patch_height = len(patch)
    patch_width = len(patch[0]) if patch else 0
    request_projection = {
        key: value
        for key, value in request.items()
        if key != "template_rgb"
    }
    request_projection["template_size"] = [patch_width, patch_height]
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "kind": "patch_template_layer",
        "candidate": candidate.to_dict(),
        "request": request_projection,
        "product_result": product_result,
        "explicit_human_commit": True,
        "frozen_patch_copied_from_existing_buffer": True,
        "raw_template_pixels_returned": False,
        "delegated_product_mutation_count": 1,
        "canvas_writer_authority": False,
        "project_layer_product_delegated": True,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }

def prepare_frozen_detection_dynamic_target_intent(
    controller: CanvasAuthoringProductController,
    *,
    view_state: str,
    automatic_freeze: bool,
    evidence_id: str,
    overlay_snapshot: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    human_confirmed: bool,
) -> dict[str, Any]:
    """Revalidate one frozen CURRENT detection and project dynamic target semantics.

    This intentionally performs no durable mutation. The selected bbox explains
    which accepted ResolvedEvidence the human meant; it is never persisted as an
    ActionTarget. A later product-owned graph authoring step must connect one of
    the already-existing fresh runtime target bridges.
    """

    current = _current_visual_projection(controller)
    candidate = prepare_frozen_detection_candidate(
        view_state=view_state,
        automatic_freeze=automatic_freeze,
        evidence_id=evidence_id,
        overlay_snapshot=overlay_snapshot,
        frozen_visual_projection=frozen_visual_projection,
        current_visual_projection=current,
    )
    intent = dynamic_target_authoring_intent_from_detection(
        candidate,
        human_confirmed=human_confirmed,
    )
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "kind": "dynamic_action_target_semantics",
        "candidate": candidate.to_dict(),
        "intent": dict(intent),
        "explicit_human_commit": True,
        "delegated_product_mutation_count": 0,
        "durable_target_mutation": False,
        "static_bbox_persisted": False,
        "static_point_persisted": False,
        "canvas_writer_authority": False,
        "project_asset_index_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


def commit_frozen_detection_dynamic_target_authoring(
    controller: CanvasAuthoringProductController,
    *,
    view_state: str,
    automatic_freeze: bool,
    evidence_id: str,
    overlay_snapshot: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    human_confirmed: bool,
    source_blueprint_path: str,
) -> dict[str, Any]:
    """Commit one reviewed accepted detection through the sealed A0.11 product seam.

    A0.10 remains the review/provenance boundary.  This function reuses that exact
    intent projection, then forwards semantic identity only to the existing
    Gameplay I/O dynamic SceneState target authoring mutation.  The selected
    Canvas bbox/point is never passed to the durable writer.
    """

    source_path = str(source_blueprint_path or "").strip()
    if not source_path:
        raise ValueError("CANVAS_DYNAMIC_TARGET_SOURCE_BLUEPRINT_REQUIRED")

    prepared = prepare_frozen_detection_dynamic_target_intent(
        controller,
        view_state=view_state,
        automatic_freeze=automatic_freeze,
        evidence_id=evidence_id,
        overlay_snapshot=overlay_snapshot,
        frozen_visual_projection=frozen_visual_projection,
        human_confirmed=human_confirmed,
    )
    intent = dict(prepared.get("intent") or {})
    entity_id = str(intent.get("entity_id", "") or "").strip()
    entity_role = str(intent.get("semantic_role", "") or "").strip()
    source_observer_ids = [
        str(item or "").strip()
        for item in list(intent.get("source_observer_ids", []) or [])
        if str(item or "").strip()
    ]
    if not entity_id or not entity_role:
        raise ValueError("CANVAS_DYNAMIC_TARGET_SEMANTIC_IDENTITY_REQUIRED")

    product_result = dict(
        controller.author_gameplay_dynamic_scene_entity_target(
            source_blueprint_path=source_path,
            entity_id=entity_id,
            entity_role=entity_role,
            source_observer_ids=source_observer_ids,
        )
        or {}
    )
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "kind": "dynamic_scene_entity_target_graph",
        "candidate": dict(prepared.get("candidate") or {}),
        "intent": intent,
        "request": {
            "source_blueprint_path": source_path,
            "entity_id": entity_id,
            "entity_role": entity_role,
            "source_observer_ids": list(source_observer_ids),
        },
        "product_result": product_result,
        "explicit_human_commit": True,
        "delegated_product_mutation_count": 1,
        "durable_target_mutation": True,
        "static_bbox_persisted": False,
        "static_point_persisted": False,
        "canvas_writer_authority": False,
        "project_asset_index_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


def commit_frozen_detection_hard_sample_handoff(
    controller: CanvasAuthoringProductController,
    *,
    view_state: str,
    automatic_freeze: bool,
    evidence_id: str,
    overlay_snapshot: Mapping[str, Any],
    frozen_visual_projection: Mapping[str, Any],
    frame_buffer: bytes | bytearray | memoryview,
    frame_width: int,
    frame_height: int,
    frame_stride: int,
    pixel_format: str,
    human_confirmed: bool,
    reason: str = "wrong_detection",
) -> dict[str, Any]:
    """Handoff one reviewed wrong detection to the existing Project dataset truth."""

    if not human_confirmed:
        from automation_studio.gameplay_canvas_authoring_ingress import (
            CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED,
            GameplayCanvasAuthoringIngressError,
        )

        raise GameplayCanvasAuthoringIngressError(
            CANVAS_AUTHORING_HUMAN_CONFIRMATION_REQUIRED
        )

    current = _current_visual_projection(controller)
    candidate = prepare_frozen_detection_candidate(
        view_state=view_state,
        automatic_freeze=automatic_freeze,
        evidence_id=evidence_id,
        overlay_snapshot=overlay_snapshot,
        frozen_visual_projection=frozen_visual_projection,
        current_visual_projection=current,
    )
    candidate_dict = candidate.to_dict()
    detection = {
        "evidence_id": candidate.evidence_id,
        "entity_id": candidate.entity_id,
        "semantic_role": candidate.semantic_role,
        "class_label": candidate.class_label,
        "confidence": float(candidate.confidence),
        "observed_coordinate_rect": list(candidate.coordinate_rect or ()),
        "source_observer_ids": list(candidate.source_observer_ids),
        "source_types": list(candidate.source_types),
        "model_resource_ids": list(candidate.model_resource_ids),
    }
    product_result = dict(
        controller.add_gameplay_detection_hard_sample(
            frame_buffer=frame_buffer,
            frame_width=int(frame_width),
            frame_height=int(frame_height),
            frame_stride=int(frame_stride),
            pixel_format=str(pixel_format),
            reason=str(reason or ""),
            visual_provenance=candidate.geometry_identity.to_dict(),
            selected_detection=detection,
        )
        or {}
    )
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "kind": "hard_sample_handoff",
        "candidate": candidate_dict,
        "reason": str(reason or ""),
        "product_result": product_result,
        "explicit_human_commit": True,
        "delegated_product_mutation_count": 1,
        "existing_annotation_project_truth": True,
        "second_dataset_truth": False,
        "ground_truth_annotation_authored": False,
        "canvas_writer_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "model_promotion_authority": False,
        "scheduler_authority": False,
    }


def gameplay_canvas_authoring_actions_authority_facts() -> dict[str, Any]:
    return {
        "schema": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA,
        "contract": GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT,
        "manual_freeze_required": True,
        "explicit_human_commit_required": True,
        "current_visual_revalidation_before_product_delegate": True,
        "product_delegate_only": True,
        "canvas_writer_authority": False,
        "project_asset_index_authority": False,
        "automatic_authoring": False,
        "static_actiontarget_geometry_authoring": False,
        "accepted_detection_target_intent_only": True,
        "durable_target_mutation": False,
        "accepted_detection_target_intent_review_required": True,
        "dynamic_target_commit_via_existing_product_service": True,
        "hard_sample_handoff_via_existing_training_dataset": True,
        "second_dataset_truth": False,
        "ground_truth_annotation_inference": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


__all__ = [
    "GAMEPLAY_CANVAS_AUTHORING_ACTIONS_SCHEMA",
    "GAMEPLAY_CANVAS_AUTHORING_ACTIONS_CONTRACT",
    "CanvasAuthoringProductController",
    "commit_frozen_region_meter_authoring",
    "commit_frozen_region_patch_template_authoring",
    "commit_frozen_region_patch_template_layer_authoring",
    "prepare_frozen_detection_dynamic_target_intent",
    "commit_frozen_detection_dynamic_target_authoring",
    "commit_frozen_detection_hard_sample_handoff",
    "gameplay_canvas_authoring_actions_authority_facts",
]
