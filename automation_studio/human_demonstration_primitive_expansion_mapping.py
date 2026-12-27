from __future__ import annotations

"""BC1 fragment builders owned by the existing Human Demonstration DR2 mapper.

The functions here are compile-time mapping helpers only. They consume exact
already-resolved evidence plus the existing authoring NodeRegistry and return the
same PrimitiveRequirementMapping contract used by DR2. They do not register a
second mapper, materialize a Blueprint, construct RuntimePlan, invoke Runner,
Capture or Input, or mutate admission/skill state.
"""

from typing import Any, Callable, Mapping

from automation_studio.action_realization_primitive_mapping import (
    MAPPING_STATUS_AMBIGUOUS,
    MAPPING_STATUS_MAPPED,
    PrimitiveConnectionDraft,
    PrimitiveNodeDraft,
    PrimitiveRequirementMapping,
    build_fragment,
    resolve_unique_nodespec,
    validate_nodespec_params,
)
from automation_studio.human_demonstration_primitive_expansion import (
    classify_keyboard_group,
    classify_mouse_drag,
)
from automation_studio.nodes.registry import NodeRegistry


def map_grouped_keyboard_if_exact(
    requirement_id: str,
    observations: list[dict[str, Any]],
    evidence_refs: list[str],
    registry: NodeRegistry,
    *,
    normalize_key: Callable[[str], str],
) -> PrimitiveRequirementMapping | None:
    """Map only when every independent observation has the same exact key group."""

    groups = []
    for observation in observations:
        primary = observation.get("events")
        if not isinstance(primary, list):
            return None
        combined: list[Mapping[str, Any]] = list(primary)
        for alternative in observation.get("structural_alternative_events", []) or []:
            if not isinstance(alternative, list):
                continue
            if len(alternative) == 2 and {
                str(item.get("action", "")) for item in alternative
            } == {"key_down", "key_up"}:
                combined.extend(alternative)
        by_sequence: dict[int, Mapping[str, Any]] = {}
        for item in combined:
            try:
                by_sequence[int(item["sequence"])] = item
            except (KeyError, TypeError, ValueError):
                return None
        group = classify_keyboard_group(
            list(by_sequence.values()),
            normalize_key=normalize_key,
        )
        if group is None:
            return None
        groups.append(group)

    identities = {(item.family, item.keys) for item in groups}
    if len(identities) != 1:
        return None
    family, keys = next(iter(identities))
    runtime_op = "hotkey" if family == "keyboard_hotkey" else "key_sequence"
    spec = resolve_unique_nodespec(
        registry,
        runtime_op=runtime_op,
        required_capabilities=("input_action", "keyboard_action", "complex_input"),
    )
    if family == "keyboard_hotkey":
        params = validate_nodespec_params(spec, {"keys": "+".join(keys)})
        timing_source = "not_applicable"
    else:
        interval_ms = next(
            (
                int(param.default)
                for param in spec.params
                if param.name == "interval_ms"
            ),
            80,
        )
        params = validate_nodespec_params(
            spec,
            {"sequence": ",".join(keys), "interval_ms": interval_ms},
        )
        timing_source = "existing_nodespec_default_not_inferred_from_demo_timing"

    node = PrimitiveNodeDraft(
        local_id="action",
        nodespec_id=spec.spec_id,
        runtime_op=str(spec.runtime.op),
        params=params,
        evidence_refs=tuple(evidence_refs),
    )
    fragment = build_fragment(
        primitive_family=family,
        nodes=(node,),
        connections=(),
        entry_local_id="action",
        entry_port=str(spec.runtime.input_exec),
        success_local_id="action",
        success_port=str(spec.runtime.output_success),
        evidence_summary={
            "independent_observation_count": len(observations),
            "normalized_keys": list(keys),
            "structural_keyboard_group_kind": family,
            "recorded_timing_replayed_as_macro": False,
            "sequence_interval_param_source": timing_source,
            "raw_input_is_capability_truth": False,
        },
    )
    return PrimitiveRequirementMapping(
        requirement_id=requirement_id,
        mapping_status=MAPPING_STATUS_MAPPED,
        primitive_family=family,
        evidence_refs=tuple(evidence_refs),
        fragment=fragment,
        diagnostics=(),
        provenance={
            "nodespec_resolution_mode": "unique_active_runtime_op_and_capability_match",
            "group_selected_by_exact_cross_observation_lifecycle_consensus": True,
            "recorded_macro_replayed": False,
            "fixed_key_rule_used": False,
            "semantic_action_name_rule_used": False,
            "graduation_fixture_rule_used": False,
        },
    )


def map_mouse_drag_exact_points(
    requirement_id: str,
    observations: list[dict[str, Any]],
    evidence_refs: list[str],
    registry: NodeRegistry,
    *,
    coordinate_space_map: Mapping[str, str],
    allowed_buttons: frozenset[str],
) -> PrimitiveRequirementMapping:
    """Map one exact drag without replaying the recorded motion trace."""

    drags = []
    for observation in observations:
        evidence = classify_mouse_drag(
            list(observation.get("events", []) or []),
            coordinate_space_map=coordinate_space_map,
            allowed_buttons=allowed_buttons,
        )
        if evidence is None:
            return PrimitiveRequirementMapping(
                requirement_id=requirement_id,
                mapping_status=MAPPING_STATUS_AMBIGUOUS,
                primitive_family="unresolved_observed_interaction",
                evidence_refs=tuple(sorted(set(evidence_refs))),
                fragment=None,
                diagnostics=("DR2_HD_MOUSE_DRAG_LIFECYCLE_NOT_EXACT",),
                provenance={
                    "source_episode_id": observation.get("source_episode_id", ""),
                    "recorded_macro_replayed": False,
                },
            )
        drags.append(evidence)

    identities = {
        (
            item.button,
            item.start_x,
            item.start_y,
            item.end_x,
            item.end_y,
            item.coordinate_space,
        )
        for item in drags
    }
    if len(identities) != 1:
        return PrimitiveRequirementMapping(
            requirement_id=requirement_id,
            mapping_status=MAPPING_STATUS_AMBIGUOUS,
            primitive_family="unresolved_observed_interaction",
            evidence_refs=tuple(sorted(set(evidence_refs))),
            fragment=None,
            diagnostics=(
                "DR2_HD_MOUSE_DRAG_TARGET_VARIANCE_REQUIRES_TARGET_ABSTRACTION",
            ),
            provenance={
                "distinct_observed_drag_count": len(identities),
                "coordinate_averaging_performed": False,
                "semantic_target_inferred_from_coordinates": False,
                "recorded_macro_replayed": False,
            },
        )

    button, start_x, start_y, end_x, end_y, coordinate_space = next(iter(identities))
    target_spec = resolve_unique_nodespec(
        registry,
        runtime_op="target_point",
        required_capabilities=("target_node", "coordinate_sensitive"),
    )
    drag_spec = resolve_unique_nodespec(
        registry,
        runtime_op="drag_target",
        required_capabilities=(
            "input_action",
            "mouse_action",
            "coordinate_sensitive",
            "action_target_consumer",
            "complex_input",
        ),
    )
    start_params = validate_nodespec_params(
        target_spec,
        {
            "x": start_x,
            "y": start_y,
            "coordinate_space": coordinate_space,
            "source_label": "human_demonstration_exact_drag_start",
        },
    )
    end_params = validate_nodespec_params(
        target_spec,
        {
            "x": end_x,
            "y": end_y,
            "coordinate_space": coordinate_space,
            "source_label": "human_demonstration_exact_drag_end",
        },
    )
    duration_ms = next(
        (
            int(param.default)
            for param in drag_spec.params
            if param.name == "duration_ms"
        ),
        300,
    )
    drag_params = validate_nodespec_params(
        drag_spec,
        {"button": button, "duration_ms": duration_ms},
    )

    start_node = PrimitiveNodeDraft(
        local_id="from_target",
        nodespec_id=target_spec.spec_id,
        runtime_op=str(target_spec.runtime.op),
        params=start_params,
        evidence_refs=tuple(evidence_refs),
    )
    end_node = PrimitiveNodeDraft(
        local_id="to_target",
        nodespec_id=target_spec.spec_id,
        runtime_op=str(target_spec.runtime.op),
        params=end_params,
        evidence_refs=tuple(evidence_refs),
    )
    action_node = PrimitiveNodeDraft(
        local_id="action",
        nodespec_id=drag_spec.spec_id,
        runtime_op=str(drag_spec.runtime.op),
        params=drag_params,
        evidence_refs=tuple(evidence_refs),
    )

    target_inputs = {item.name: item for item in target_spec.inputs}
    target_outputs = {item.name: item for item in target_spec.outputs}
    drag_inputs = {item.name: item for item in drag_spec.inputs}
    checks = (
        (
            target_outputs.get(str(target_spec.runtime.output_success)),
            target_inputs.get(str(target_spec.runtime.input_exec)),
            "exec",
            "exec",
        ),
        (
            target_outputs.get(str(target_spec.runtime.output_success)),
            drag_inputs.get(str(drag_spec.runtime.input_exec)),
            "exec",
            "exec",
        ),
        (
            target_outputs.get("target"),
            drag_inputs.get("from_target"),
            "data",
            "action_target",
        ),
        (
            target_outputs.get("target"),
            drag_inputs.get("to_target"),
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
        raise ValueError("DR2_BC1_NODESPEC_PORT_CONTRACT_MISMATCH")

    connections = (
        PrimitiveConnectionDraft(
            "from_target",
            str(target_spec.runtime.output_success),
            "to_target",
            str(target_spec.runtime.input_exec),
            "exec",
            "exec",
        ),
        PrimitiveConnectionDraft(
            "to_target",
            str(target_spec.runtime.output_success),
            "action",
            str(drag_spec.runtime.input_exec),
            "exec",
            "exec",
        ),
        PrimitiveConnectionDraft(
            "from_target",
            "target",
            "action",
            "from_target",
            "data",
            "action_target",
        ),
        PrimitiveConnectionDraft(
            "to_target",
            "target",
            "action",
            "to_target",
            "data",
            "action_target",
        ),
    )
    fragment = build_fragment(
        primitive_family="mouse_drag_exact_points",
        nodes=(start_node, end_node, action_node),
        connections=connections,
        entry_local_id="from_target",
        entry_port=str(target_spec.runtime.input_exec),
        success_local_id="action",
        success_port=str(drag_spec.runtime.output_success),
        evidence_summary={
            "independent_observation_count": len(observations),
            "button": button,
            "start": {"x": start_x, "y": start_y},
            "end": {"x": end_x, "y": end_y},
            "coordinate_space": coordinate_space,
            "observed_duration_ms_min": min(item.duration_ms for item in drags),
            "observed_duration_ms_max": max(item.duration_ms for item in drags),
            "duration_param_source": "existing_nodespec_default_not_inferred_from_demo_timing",
            "intermediate_motion_path_replayed": False,
            "semantic_target_inferred_from_coordinates": False,
            "coordinate_averaging_performed": False,
            "raw_input_is_capability_truth": False,
        },
    )
    return PrimitiveRequirementMapping(
        requirement_id=requirement_id,
        mapping_status=MAPPING_STATUS_MAPPED,
        primitive_family="mouse_drag_exact_points",
        evidence_refs=tuple(evidence_refs),
        fragment=fragment,
        diagnostics=(),
        provenance={
            "nodespec_resolution_mode": "unique_active_runtime_op_and_capability_match",
            "exact_structural_drag_lifecycle_required": True,
            "recorded_macro_replayed": False,
            "fixed_coordinate_rule_used": False,
            "semantic_action_name_rule_used": False,
            "graduation_fixture_rule_used": False,
        },
    )


__all__ = [
    "map_grouped_keyboard_if_exact",
    "map_mouse_drag_exact_points",
]
