from __future__ import annotations

"""LWX3 deterministic prefill + structured human authoring form helpers.

This module is UI/product-form hygiene only.  It derives display/default values from
already-authoritative candidate/realization evidence and validates the small set of
explicit Ambient primitive fields supported by the existing AL2 mapper.  It persists
nothing and owns no Blueprint, RuntimePlan, Runner, Capture, input, Registry, review,
or admission authority.
"""

from copy import deepcopy
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.self_authoring_behavior import SelfAuthoringEnvironmentContract


LEARNING_WORKFLOW_AUTHORING_FORM_SCHEMA = "koyori_learning_workflow_authoring_form_v0_1"
LEARNING_WORKFLOW_AUTHORING_FORM_CONTRACT = (
    "deterministic_prefill_from_existing_authoritative_learning_evidence_plus_structured_"
    "explicit_human_ambient_primitive_forms_no_opaque_literal_semantic_guessing_no_raw_json_"
    "required_for_common_primitives_no_persistence_no_auto_review_no_auto_run_no_auto_admission_"
    "no_blueprint_runtimeplan_runner_capture_input_registry_authority_v0_1"
)

PRIMITIVE_KEYBOARD_PRESS = "keyboard_press"
PRIMITIVE_MOUSE_CLICK_EXACT_POINT = "mouse_button_click_exact_point"
SUPPORTED_AMBIENT_PRIMITIVES = (
    PRIMITIVE_KEYBOARD_PRESS,
    PRIMITIVE_MOUSE_CLICK_EXACT_POINT,
)
_ALLOWED_MOUSE_BUTTONS = ("left", "right", "middle")
_ALLOWED_COORDINATE_SPACES = ("window_client", "screen")


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _safe_slug(value: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[^0-9A-Za-z._-]+", "_", text).strip("._-")
    return text or "learned_action"


def default_capability_id(intent_family: str) -> str:
    return f"learned.capability.{_safe_slug(intent_family)}"


def scalar_edit_text(value: Any) -> str:
    """Stable editable representation without interpreting opaque prose."""
    if value is None:
        return ""
    if isinstance(value, (bool, int, float)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def find_exact_ambient_realization_candidate(
    candidates: Sequence[Mapping[str, Any]],
    *,
    proposal_id: str = "",
    resolution_id: str = "",
) -> dict[str, Any]:
    """Resolve Ambient realization by exact durable lineage only, never by count/order."""
    proposal = str(proposal_id or "").strip()
    resolution = str(resolution_id or "").strip()
    matches: list[dict[str, Any]] = []
    for raw in candidates:
        if not isinstance(raw, Mapping):
            continue
        item = dict(raw)
        provenance = _mapping(item.get("provenance"))
        if proposal and str(provenance.get("source_capability_candidate_proposal_id", "") or "") != proposal:
            continue
        if resolution and str(provenance.get("source_capability_candidate_grounding_resolution_id", "") or "") != resolution:
            continue
        if proposal or resolution:
            matches.append(item)
    if len(matches) != 1:
        return {}
    return matches[0]


def inspect_project_learning_environment_contract(
    blueprint_paths: Sequence[str | Path],
) -> dict[str, Any]:
    """Read an existing formal environment contract from Project-selected Blueprints.

    Missing metadata is not an error and no contract is invented.  Multiple distinct
    valid contract ids are reported as an explicit conflict so ordinary UI can fail
    closed and leave exact engineering repair to Advanced.
    """

    contracts: dict[str, dict[str, Any]] = {}
    sources: dict[str, list[str]] = {}
    inspected_paths: list[str] = []
    invalid: list[dict[str, str]] = []
    for raw_path in blueprint_paths:
        text = str(raw_path or "").strip()
        if not text:
            continue
        path = Path(text).expanduser().resolve(strict=False)
        normalized = str(path)
        if normalized in inspected_paths:
            continue
        inspected_paths.append(normalized)
        if not path.is_file():
            invalid.append({"path": normalized, "reason": "BLUEPRINT_MISSING"})
            continue
        try:
            project = load_blueprint_v2(path)
            payload = dict(getattr(project, "meta", {}) or {}).get(
                "self_authoring_environment_contract"
            )
            if not isinstance(payload, Mapping):
                continue
            contract = SelfAuthoringEnvironmentContract.from_seed_project(project)
        except Exception as exc:
            invalid.append(
                {
                    "path": normalized,
                    "reason": f"{type(exc).__name__}:{exc}",
                }
            )
            continue
        contract_id = str(contract.contract_id or "").strip()
        contracts.setdefault(contract_id, contract.to_dict())
        sources.setdefault(contract_id, []).append(normalized)

    if len(contracts) == 1:
        contract_id = next(iter(contracts))
        return {
            "schema": "project_learning_environment_context_v0_1",
            "status": "READY",
            "environment_contract_id": contract_id,
            "environment_contract": deepcopy(contracts[contract_id]),
            "source_blueprint_paths": list(sources.get(contract_id, [])),
            "inspected_blueprint_paths": inspected_paths,
            "invalid_sources": invalid,
            "formal_existing_contract_reused": True,
            "contract_invented": False,
            "mutation_authority": False,
        }
    return {
        "schema": "project_learning_environment_context_v0_1",
        "status": "MISSING" if not contracts else "CONFLICT",
        "environment_contract_id": "",
        "environment_contract": {},
        "source_blueprint_paths": [],
        "inspected_blueprint_paths": inspected_paths,
        "candidate_contract_ids": sorted(contracts),
        "invalid_sources": invalid,
        "formal_existing_contract_reused": False,
        "contract_invented": False,
        "mutation_authority": False,
    }


def build_candidate_authoring_prefill(
    candidate: Mapping[str, Any],
    *,
    ambient_realization_candidate: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build deterministic form defaults without inventing typed SceneState semantics.

    HD10A before/after human literals are intentionally opaque.  They are surfaced as
    reference text only and are *not* converted to booleans, scene paths, operators,
    or expected values.  If a grounded Ambient ActionRealizationCandidate already
    exists, its typed precondition/effect/applicability facts may be projected back as
    authoritative read-derived prefill.
    """

    item = _mapping(candidate)
    ambient = _mapping(ambient_realization_candidate)
    labels = [str(value).strip() for value in list(item.get("human_semantic_labels", []) or []) if str(value).strip()]

    intent = str(ambient.get("semantic_action_role", "") or "").strip()
    intent_source = "ambient_grounded_realization" if intent else ""
    if not intent and labels:
        intent = labels[0]
        intent_source = "human_semantic_label"

    environment_contract_id = str(ambient.get("environment_contract_id", "") or "").strip()
    precondition = _mapping(ambient.get("precondition_signature"))
    effect = _mapping(ambient.get("effect_signature"))
    pre_path = str(precondition.get("scene_path", "") or "").strip()
    effect_path = str(effect.get("scene_path", "") or "").strip()
    typed_scene_path = pre_path if pre_path and pre_path == effect_path else ""
    has_typed_transition = bool(
        typed_scene_path
        and str(precondition.get("operator", "") or "") == "eq"
        and str(effect.get("operator", "") or "") == "eq"
        and "expected" in precondition
        and "expected" in effect
    )

    return {
        "schema": LEARNING_WORKFLOW_AUTHORING_FORM_SCHEMA,
        "contract": LEARNING_WORKFLOW_AUTHORING_FORM_CONTRACT,
        "proposal_id": str(item.get("source_capability_candidate_proposal_id", "") or ""),
        "resolution_id": str(item.get("hd10c_resolution_id", "") or ""),
        "intent_family": intent,
        "intent_family_source": intent_source,
        "capability_id": default_capability_id(intent) if intent else "",
        "environment_contract_id": environment_contract_id,
        "composition_family": "ui_interaction",
        "scene_path": typed_scene_path if has_typed_transition else "",
        "before_expected_text": scalar_edit_text(precondition.get("expected")) if has_typed_transition else "",
        "after_expected_text": scalar_edit_text(effect.get("expected")) if has_typed_transition else "",
        "side_effect_policy": "SEND_INPUT",
        "opaque_before_human_literal": str(item.get("candidate_precondition_normalized_human_literal", "") or ""),
        "opaque_after_human_literal": str(item.get("candidate_post_effect_normalized_human_literal", "") or ""),
        "typed_transition_prefill_available": has_typed_transition,
        "environment_contract_prefill_available": bool(environment_contract_id),
        "opaque_human_literals_interpreted_as_typed_scene_semantics": False,
        "automatic_scene_path_inference_performed": False,
        "automatic_expected_value_inference_performed": False,
        "persistent_state_created": False,
        "mutation_authority": False,
        "blueprint_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "registry_mutation_authority": False,
        "admission_authority": False,
    }


def build_ambient_primitive_params(
    primitive_family: str,
    *,
    key: str = "",
    duration: float = 0.0,
    button: str = "left",
    x: int = 0,
    y: int = 0,
    coordinate_space: str = "window_client",
) -> dict[str, Any]:
    """Build the existing AL2 mapper payload from structured explicit human fields."""

    family = str(primitive_family or "").strip()
    if family == PRIMITIVE_KEYBOARD_PRESS:
        normalized_key = str(key or "").strip()
        if not normalized_key or len(normalized_key) > 64 or any(ord(ch) < 32 for ch in normalized_key):
            raise ValueError("LWX3_AMBIENT_KEYBOARD_KEY_REQUIRED")
        try:
            normalized_duration = float(duration)
        except (TypeError, ValueError) as exc:
            raise ValueError("LWX3_AMBIENT_KEYBOARD_DURATION_INVALID") from exc
        if normalized_duration < 0.0 or normalized_duration > 60.0:
            raise ValueError("LWX3_AMBIENT_KEYBOARD_DURATION_OUT_OF_RANGE")
        return {"key": normalized_key, "duration": normalized_duration}

    if family == PRIMITIVE_MOUSE_CLICK_EXACT_POINT:
        normalized_button = str(button or "").strip().lower()
        if normalized_button not in _ALLOWED_MOUSE_BUTTONS:
            raise ValueError("LWX3_AMBIENT_MOUSE_BUTTON_INVALID")
        normalized_space = str(coordinate_space or "").strip()
        if normalized_space not in _ALLOWED_COORDINATE_SPACES:
            raise ValueError("LWX3_AMBIENT_MOUSE_COORDINATE_SPACE_INVALID")
        try:
            normalized_x = int(x)
            normalized_y = int(y)
        except (TypeError, ValueError) as exc:
            raise ValueError("LWX3_AMBIENT_MOUSE_COORDINATE_INVALID") from exc
        return {
            "button": normalized_button,
            "x": normalized_x,
            "y": normalized_y,
            "coordinate_space": normalized_space,
        }

    raise ValueError("LWX3_AMBIENT_PRIMITIVE_FAMILY_UNSUPPORTED")


__all__ = [
    "LEARNING_WORKFLOW_AUTHORING_FORM_CONTRACT",
    "LEARNING_WORKFLOW_AUTHORING_FORM_SCHEMA",
    "PRIMITIVE_KEYBOARD_PRESS",
    "PRIMITIVE_MOUSE_CLICK_EXACT_POINT",
    "SUPPORTED_AMBIENT_PRIMITIVES",
    "build_ambient_primitive_params",
    "build_candidate_authoring_prefill",
    "default_capability_id",
    "find_exact_ambient_realization_candidate",
    "inspect_project_learning_environment_contract",
    "scalar_edit_text",
]
