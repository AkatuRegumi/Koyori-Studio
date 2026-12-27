from __future__ import annotations

"""BC2 DR2 fragment builder for an existing SceneState visual target identity."""

from typing import Any, Mapping

from automation_studio.action_realization_primitive_mapping import (
    MAPPING_STATUS_MAPPED,
    PrimitiveConnectionDraft,
    PrimitiveNodeDraft,
    PrimitiveRequirementMapping,
    build_fragment,
    resolve_unique_nodespec,
    validate_nodespec_params,
)
from automation_studio.human_demonstration_visual_target_abstraction import (
    derive_scene_target_binding,
)
from automation_studio.nodes.registry import NodeRegistry


def map_mouse_click_via_scene_target_if_exact(
    requirement_id: str,
    observations: list[dict[str, Any]],
    evidence_refs: list[str],
    registry: NodeRegistry,
    *,
    coordinate_space_map: Mapping[str, str],
    allowed_buttons: frozenset[str],
) -> PrimitiveRequirementMapping | None:
    """Map changed click coordinates only through one stable existing SceneState target."""

    binding = derive_scene_target_binding(
        observations,
        coordinate_space_map=coordinate_space_map,
        allowed_buttons=allowed_buttons,
    )
    if binding is None:
        return None

    scene_spec = resolve_unique_nodespec(
        registry,
        runtime_op="scene_state_source",
        required_capabilities=("scene_state_source", "host_capability", "no_input"),
    )
    target_spec = resolve_unique_nodespec(
        registry,
        runtime_op="target_from_scene_state",
        required_capabilities=(
            "target_node",
            "scene_state_target_bridge",
            "dynamic_action_target",
            "fresh_evidence_required",
        ),
    )
    click_spec = resolve_unique_nodespec(
        registry,
        runtime_op="mouse_click",
        required_capabilities=("input_action", "mouse_action"),
    )

    scene_params = validate_nodespec_params(
        scene_spec,
        {
            "required_fresh": True,
        },
    )
    target_params = validate_nodespec_params(
        target_spec,
        {
            "navigation_path": binding.navigation_path,
            "require_visible": True,
            "require_fresh": True,
            "expected_target_id": binding.target_id,
            "offset_x": binding.offset_x,
            "offset_y": binding.offset_y,
        },
    )
    click_params = validate_nodespec_params(
        click_spec,
        {
            "target_mode": "connected_action_target",
            "button": binding.button,
        },
    )

    scene_node = PrimitiveNodeDraft(
        local_id="scene",
        nodespec_id=scene_spec.spec_id,
        runtime_op=str(scene_spec.runtime.op),
        params=scene_params,
        evidence_refs=tuple(evidence_refs),
    )
    target_node = PrimitiveNodeDraft(
        local_id="target",
        nodespec_id=target_spec.spec_id,
        runtime_op=str(target_spec.runtime.op),
        params=target_params,
        evidence_refs=tuple(evidence_refs),
    )
    action_node = PrimitiveNodeDraft(
        local_id="action",
        nodespec_id=click_spec.spec_id,
        runtime_op=str(click_spec.runtime.op),
        params=click_params,
        evidence_refs=tuple(evidence_refs),
    )

    scene_outputs = {item.name: item for item in scene_spec.outputs}
    target_inputs = {item.name: item for item in target_spec.inputs}
    target_outputs = {item.name: item for item in target_spec.outputs}
    click_inputs = {item.name: item for item in click_spec.inputs}
    checks = (
        (
            scene_outputs.get(str(scene_spec.runtime.output_success)),
            target_inputs.get(str(target_spec.runtime.input_exec)),
            "exec",
            "exec",
        ),
        (
            scene_outputs.get("scene_state"),
            target_inputs.get("scene_state"),
            "data",
            "scene_state",
        ),
        (
            target_outputs.get(str(target_spec.runtime.output_success)),
            click_inputs.get(str(click_spec.runtime.input_exec)),
            "exec",
            "exec",
        ),
        (
            target_outputs.get("target"),
            click_inputs.get("target"),
            "data",
            "action_target",
        ),
    )
    if any(
        source is None
        or target is None
        or source.layer != layer
        or target.layer != layer
        or source.port_type != port_type
        or target.port_type != port_type
        for source, target, layer, port_type in checks
    ):
        raise ValueError("DR2_BC2_NODESPEC_PORT_CONTRACT_MISMATCH")

    connections = (
        PrimitiveConnectionDraft(
            "scene",
            str(scene_spec.runtime.output_success),
            "target",
            str(target_spec.runtime.input_exec),
            "exec",
            "exec",
        ),
        PrimitiveConnectionDraft(
            "scene",
            "scene_state",
            "target",
            "scene_state",
            "data",
            "scene_state",
        ),
        PrimitiveConnectionDraft(
            "target",
            str(target_spec.runtime.output_success),
            "action",
            str(click_spec.runtime.input_exec),
            "exec",
            "exec",
        ),
        PrimitiveConnectionDraft(
            "target",
            "target",
            "action",
            "target",
            "data",
            "action_target",
        ),
    )
    fragment = build_fragment(
        primitive_family="mouse_button_click_scene_target",
        nodes=(scene_node, target_node, action_node),
        connections=connections,
        entry_local_id="scene",
        entry_port=str(scene_spec.runtime.input_exec),
        success_local_id="action",
        success_port=str(click_spec.runtime.output_success),
        evidence_summary={
            "independent_observation_count": len(observations),
            "target_id": binding.target_id,
            "button": binding.button,
            "navigation_path": binding.navigation_path,
            "coordinate_space": binding.coordinate_space,
            "offset_x": binding.offset_x,
            "offset_y": binding.offset_y,
            "observed_click_points": [list(item) for item in binding.observed_click_points],
            "observed_target_points": [list(item) for item in binding.observed_target_points],
            "scene_frame_ids": list(binding.scene_frame_ids),
            "navigation_evidence_ids": list(binding.navigation_evidence_ids),
            "target_position_changed_across_demonstrations": True,
            "target_identity_from_existing_scene_state": True,
            "scene_state_requires_accepted_resolved_evidence": True,
            "coordinate_averaging_performed": False,
            "semantic_target_inferred_from_coordinates": False,
            "new_recognition_performed": False,
            "second_capture_producer": False,
            "raw_input_is_capability_truth": False,
        },
    )
    return PrimitiveRequirementMapping(
        requirement_id=requirement_id,
        mapping_status=MAPPING_STATUS_MAPPED,
        primitive_family="mouse_button_click_scene_target",
        evidence_refs=tuple(evidence_refs),
        fragment=fragment,
        diagnostics=(),
        provenance={
            "nodespec_resolution_mode": "unique_active_runtime_op_and_capability_match",
            "stable_target_identity_source": "existing_scene_state_navigation.target_id",
            "expected_target_id": binding.target_id,
            "dynamic_position_source": "fresh_scene_state_navigation.target_position",
            "fixed_coordinate_rule_used": False,
            "coordinate_averaging_performed": False,
            "semantic_action_name_rule_used": False,
            "recognition_authority_added": False,
            "capture_authority_added": False,
            "runner_authority_added": False,
        },
    )


__all__ = ["map_mouse_click_via_scene_target_if_exact"]
