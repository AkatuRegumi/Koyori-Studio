from __future__ import annotations

"""AL2/G2 explicit-human primitive correction for Ambient realization candidates.

Ambient observation can establish a repeatedly reviewed state transition, but it does
not observe the causal keyboard/mouse action that produced that transition.  This
mapper therefore accepts only an *explicit human correction* supplied after HD10C
semantic grounding and maps that correction against the existing authoring-visible
NodeSpec/PortSpec/ParamSpec registry.

It never infers input from a semantic role, transition signature, window title,
fixture identity, or coordinates.  It produces only the same source-neutral DR2
``PrimitiveFragmentDraft`` consumed by canonical DR3 Blueprint authoring.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.action_realization import ActionRealizationCandidate
from automation_studio.action_realization_primitive_mapping import (
    MAPPING_STATUS_AMBIGUOUS,
    MAPPING_STATUS_MAPPED,
    ActionRealizationPrimitiveMappingError,
    PrimitiveConnectionDraft,
    PrimitiveNodeDraft,
    PrimitiveRequirementMapping,
    build_fragment,
    resolve_unique_nodespec,
    validate_nodespec_params,
)
from automation_studio.ambient_learning_action_realization_provider import (
    AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
    AmbientLearningActionRealizationProvider,
)
from automation_studio.nodes.registry import NodeRegistry


AMBIENT_EXPLICIT_PRIMITIVE_MAPPER_ID = "ambient_learning_explicit_human_primitive_correction_mapper_v0_1"
AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_SCHEMA = "ambient_learning_explicit_primitive_correction_v0_1"
AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_CONTRACT = (
    "explicit_human_post_grounding_primitive_correction_for_pure_ambient_realization_"
    "mapped_only_through_existing_authoring_nodespec_portspec_paramspec_no_causal_input_"
    "inference_no_blueprint_no_runtimeplan_no_runner_no_capture_no_input_no_admission_v0_1"
)

PRIMITIVE_KEYBOARD_PRESS = "keyboard_press"
PRIMITIVE_MOUSE_CLICK_EXACT_POINT = "mouse_button_click_exact_point"
_ALLOWED_FAMILIES = frozenset({PRIMITIVE_KEYBOARD_PRESS, PRIMITIVE_MOUSE_CLICK_EXACT_POINT})
_ALLOWED_MOUSE_BUTTONS = frozenset({"left", "right", "middle"})
_ALLOWED_COORDINATE_SPACES = frozenset({"screen", "window_client"})


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")


def _digest(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value)).hexdigest()


def _strict_object(value: Any, *, allowed: set[str], required: set[str], code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ActionRealizationPrimitiveMappingError(code)
    payload = deepcopy(dict(value))
    unknown = sorted(set(payload) - allowed)
    missing = sorted(required - set(payload))
    if unknown:
        raise ActionRealizationPrimitiveMappingError(f"{code}_UNKNOWN_FIELD", ",".join(unknown))
    if missing:
        raise ActionRealizationPrimitiveMappingError(f"{code}_MISSING_FIELD", ",".join(missing))
    return payload


def _text(value: Any, *, code: str, max_len: int = 256) -> str:
    if not isinstance(value, str):
        raise ActionRealizationPrimitiveMappingError(code)
    text = value.strip()
    if not text or len(text) > max_len or any(ord(ch) < 32 for ch in text):
        raise ActionRealizationPrimitiveMappingError(code)
    return text


def _ambiguous_all(
    candidate: ActionRealizationCandidate,
    *,
    diagnostic: str,
    correction_hash: str,
) -> tuple[PrimitiveRequirementMapping, ...]:
    return tuple(
        PrimitiveRequirementMapping(
            requirement_id=requirement.requirement_id,
            mapping_status=MAPPING_STATUS_AMBIGUOUS,
            primitive_family="explicit_human_correction_unresolved",
            evidence_refs=tuple(sorted(set(requirement.evidence_refs) | {f"ambient.human_correction:{correction_hash}"})),
            fragment=None,
            diagnostics=(diagnostic,),
            provenance={
                "explicit_human_primitive_correction": True,
                "ambient_causal_input_inference_performed": False,
                "semantic_action_name_rule_used": False,
                "graduation_fixture_rule_used": False,
            },
        )
        for requirement in candidate.primitive_requirements
    )


class AmbientLearningExplicitHumanPrimitiveMapper:
    mapper_id = AMBIENT_EXPLICIT_PRIMITIVE_MAPPER_ID
    source_kind = AMBIENT_LEARNING_REALIZATION_SOURCE_KIND

    def map_candidate(
        self,
        candidate: ActionRealizationCandidate,
        source_payload: Mapping[str, Any],
        *,
        registry: NodeRegistry,
    ) -> tuple[PrimitiveRequirementMapping, ...]:
        if not isinstance(source_payload, Mapping):
            raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_CORRECTION_SOURCE_PAYLOAD_REQUIRED")
        projection = source_payload.get("projection")
        resolution_id = _text(
            source_payload.get("resolution_id", ""),
            code="AL2_AMBIENT_CORRECTION_RESOLUTION_ID_REQUIRED",
        )
        correction = _strict_object(
            source_payload.get("human_primitive_correction"),
            allowed={"schema", "contract", "primitive_family", "params", "human_reference", "human_notes"},
            required={"primitive_family", "params", "human_reference"},
            code="AL2_AMBIENT_CORRECTION_OBJECT_INVALID",
        )
        if correction.get("schema", AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_SCHEMA) != AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_SCHEMA:
            raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_CORRECTION_SCHEMA_MISMATCH")
        if correction.get("contract", AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_CONTRACT) != AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_CONTRACT:
            raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_CORRECTION_CONTRACT_MISMATCH")
        family = _text(correction["primitive_family"], code="AL2_AMBIENT_CORRECTION_PRIMITIVE_FAMILY_REQUIRED")
        if family not in _ALLOWED_FAMILIES:
            raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_CORRECTION_PRIMITIVE_FAMILY_UNSUPPORTED", family)
        human_reference = _text(correction["human_reference"], code="AL2_AMBIENT_CORRECTION_HUMAN_REFERENCE_REQUIRED")
        params = _strict_object(
            correction["params"],
            allowed={"key", "duration", "button", "x", "y", "coordinate_space"},
            required=set(),
            code="AL2_AMBIENT_CORRECTION_PARAMS_INVALID",
        )

        # Exact pairing with the Ambient provider protects source authority.  This
        # check intentionally happens before reading correction values.
        realized = AmbientLearningActionRealizationProvider().realize(
            {"projection": projection, "resolution_id": resolution_id}
        )
        if len(realized) != 1 or realized[0].candidate_id != candidate.candidate_id:
            raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_CORRECTION_SOURCE_CANDIDATE_IDENTITY_MISMATCH")
        if len(candidate.primitive_requirements) != 1:
            correction_hash = _digest(correction)
            return _ambiguous_all(
                candidate,
                diagnostic="AL2_AMBIENT_MULTIPLE_BEHAVIOR_VARIANTS_REQUIRE_EXPLICIT_VARIANT_RESOLUTION",
                correction_hash=correction_hash,
            )

        correction_identity = {
            "candidate_id": candidate.candidate_id,
            "resolution_id": resolution_id,
            "primitive_family": family,
            "params": params,
            "human_reference": human_reference,
            "human_notes": str(correction.get("human_notes", "") or ""),
            "contract": AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_CONTRACT,
        }
        correction_hash = _digest(correction_identity)
        requirement = candidate.primitive_requirements[0]
        evidence_refs = tuple(sorted(set(requirement.evidence_refs) | {f"ambient.human_correction:{correction_hash}"}))

        if family == PRIMITIVE_KEYBOARD_PRESS:
            exact = _strict_object(
                params,
                allowed={"key", "duration"},
                required={"key"},
                code="AL2_AMBIENT_KEYBOARD_CORRECTION_PARAMS_INVALID",
            )
            key = _text(exact["key"], code="AL2_AMBIENT_KEYBOARD_CORRECTION_KEY_REQUIRED", max_len=64).lower()
            try:
                duration = float(exact.get("duration", 0.0))
            except (TypeError, ValueError) as exc:
                raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_KEYBOARD_CORRECTION_DURATION_INVALID") from exc
            spec = resolve_unique_nodespec(
                registry,
                runtime_op="key_press",
                required_capabilities=("input_action", "keyboard_action"),
            )
            node_params = validate_nodespec_params(spec, {"key": key, "duration": duration})
            node = PrimitiveNodeDraft(
                local_id="action",
                nodespec_id=spec.spec_id,
                runtime_op=str(spec.runtime.op),
                params=node_params,
                evidence_refs=evidence_refs,
            )
            fragment = build_fragment(
                primitive_family=PRIMITIVE_KEYBOARD_PRESS,
                nodes=(node,),
                connections=(),
                entry_local_id="action",
                entry_port=str(spec.runtime.input_exec),
                success_local_id="action",
                success_port=str(spec.runtime.output_success),
                evidence_summary={
                    "source_kind": AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
                    "explicit_human_primitive_correction": True,
                    "human_reference": human_reference,
                    "human_correction_hash": correction_hash,
                    "ambient_causal_input_inference_performed": False,
                    "semantic_action_name_rule_used": False,
                    "graduation_fixture_rule_used": False,
                },
            )
        else:
            exact = _strict_object(
                params,
                allowed={"button", "x", "y", "coordinate_space"},
                required={"button", "x", "y", "coordinate_space"},
                code="AL2_AMBIENT_MOUSE_CORRECTION_PARAMS_INVALID",
            )
            button = _text(exact["button"], code="AL2_AMBIENT_MOUSE_CORRECTION_BUTTON_REQUIRED").lower()
            if button not in _ALLOWED_MOUSE_BUTTONS:
                raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_MOUSE_CORRECTION_BUTTON_UNSUPPORTED", button)
            coordinate_space = _text(
                exact["coordinate_space"], code="AL2_AMBIENT_MOUSE_CORRECTION_COORDINATE_SPACE_REQUIRED"
            )
            if coordinate_space not in _ALLOWED_COORDINATE_SPACES:
                raise ActionRealizationPrimitiveMappingError(
                    "AL2_AMBIENT_MOUSE_CORRECTION_COORDINATE_SPACE_UNSUPPORTED", coordinate_space
                )
            try:
                x, y = int(exact["x"]), int(exact["y"])
            except (TypeError, ValueError) as exc:
                raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_MOUSE_CORRECTION_COORDINATE_INVALID") from exc
            target_spec = resolve_unique_nodespec(
                registry,
                runtime_op="target_point",
                required_capabilities=("target_node", "coordinate_sensitive"),
            )
            click_spec = resolve_unique_nodespec(
                registry,
                runtime_op="mouse_click",
                required_capabilities=("input_action", "mouse_action"),
            )
            target_params = validate_nodespec_params(
                target_spec,
                {
                    "x": x,
                    "y": y,
                    "coordinate_space": coordinate_space,
                    "source_label": "ambient_explicit_human_exact_point",
                },
            )
            click_params = validate_nodespec_params(
                click_spec,
                {"target_mode": "connected_action_target", "button": button},
            )
            target_outputs = {item.name: item for item in target_spec.outputs}
            click_inputs = {item.name: item for item in click_spec.inputs}
            pairs = (
                (str(target_spec.runtime.output_success), str(click_spec.runtime.input_exec), "exec", "exec"),
                ("target", "target", "data", "action_target"),
            )
            for src_port, dst_port, layer, port_type in pairs:
                src = target_outputs.get(src_port)
                dst = click_inputs.get(dst_port)
                if src is None or dst is None:
                    raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_MOUSE_CORRECTION_PORT_CONTRACT_MISSING")
                if src.layer != layer or dst.layer != layer or src.port_type != port_type or dst.port_type != port_type:
                    raise ActionRealizationPrimitiveMappingError("AL2_AMBIENT_MOUSE_CORRECTION_PORT_CONTRACT_MISMATCH")
            target_node = PrimitiveNodeDraft(
                local_id="target",
                nodespec_id=target_spec.spec_id,
                runtime_op=str(target_spec.runtime.op),
                params=target_params,
                evidence_refs=evidence_refs,
            )
            click_node = PrimitiveNodeDraft(
                local_id="action",
                nodespec_id=click_spec.spec_id,
                runtime_op=str(click_spec.runtime.op),
                params=click_params,
                evidence_refs=evidence_refs,
            )
            fragment = build_fragment(
                primitive_family=PRIMITIVE_MOUSE_CLICK_EXACT_POINT,
                nodes=(target_node, click_node),
                connections=(
                    PrimitiveConnectionDraft("target", str(target_spec.runtime.output_success), "action", str(click_spec.runtime.input_exec), "exec", "exec"),
                    PrimitiveConnectionDraft("target", "target", "action", "target", "data", "action_target"),
                ),
                entry_local_id="target",
                entry_port=str(target_spec.runtime.input_exec),
                success_local_id="action",
                success_port=str(click_spec.runtime.output_success),
                evidence_summary={
                    "source_kind": AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
                    "explicit_human_primitive_correction": True,
                    "human_reference": human_reference,
                    "human_correction_hash": correction_hash,
                    "coordinate_space": coordinate_space,
                    "ambient_causal_input_inference_performed": False,
                    "semantic_target_inferred_from_coordinates": False,
                    "graduation_fixture_rule_used": False,
                },
            )

        return (
            PrimitiveRequirementMapping(
                requirement_id=requirement.requirement_id,
                mapping_status=MAPPING_STATUS_MAPPED,
                primitive_family=family,
                evidence_refs=evidence_refs,
                fragment=fragment,
                diagnostics=(),
                provenance={
                    "nodespec_resolution_mode": "unique_active_runtime_op_and_capability_match",
                    "explicit_human_primitive_correction": True,
                    "human_reference": human_reference,
                    "human_correction_hash": correction_hash,
                    "ambient_causal_input_inference_performed": False,
                    "semantic_action_name_rule_used": False,
                    "graduation_fixture_rule_used": False,
                },
            ),
        )


__all__ = [
    "AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_SCHEMA",
    "AMBIENT_EXPLICIT_PRIMITIVE_CORRECTION_CONTRACT",
    "AMBIENT_EXPLICIT_PRIMITIVE_MAPPER_ID",
    "PRIMITIVE_KEYBOARD_PRESS",
    "PRIMITIVE_MOUSE_CLICK_EXACT_POINT",
    "AmbientLearningExplicitHumanPrimitiveMapper",
]
