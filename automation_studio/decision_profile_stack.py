from __future__ import annotations

"""Layer 6I contextual BehaviorProfile / RouteProfile selection.

The stack is a saved authoring resource that only selects and composes already
sealed BehaviorProfile and RouteProfile resources against one fresh SceneState.
It owns no executor/controller/input/capture/model/Runner authority.
"""

import math
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping, TYPE_CHECKING

from automation_studio.behavior_profile import (
    BEHAVIOR_PROFILE_CONTRACT,
    BEHAVIOR_PROFILE_RESOURCE_TYPE,
    resolve_behavior_profile_resource,
)
from automation_studio.route_profile import (
    ROUTE_PROFILE_CONTRACT,
    ROUTE_PROFILE_RESOURCE_TYPE,
    resolve_route_profile_resource,
    evaluate_route_profile,
)
from automation_studio.declarative_candidate_evaluator import evaluate_declarative_candidate_rules
from automation_studio.scene_condition_evaluator import _scene_is_fresh

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
    from automation_studio.declarative_candidate_evaluator import StrategyUtilityProjector

DECISION_PROFILE_STACK_RESOURCE_TYPE = "decision_profile_stack"
DECISION_PROFILE_STACK_SCHEMA = "decision_profile_stack_v0_1"
DECISION_PROFILE_STACK_OP = "contextual_decision_profile_stack"
DECISION_PROFILE_STACK_REVALIDATION_SCHEMA = "decision_profile_stack_revalidation_context_v0_1"
DECISION_PROFILE_STACK_REVALIDATION_CONTRACT = (
    "saved_contextual_decision_profile_stack_exact_pre_issue_revalidation_"
    "same_candidate_continuity_higher_priority_guard_no_input_v0_1"
)
DECISION_PROFILE_STACK_CONTRACT = (
    "saved_contextual_behavior_route_profile_selection_fresh_scenestate_most_specific_per_kind_"
    "existing_evaluators_unified_candidate_pool_no_executor_no_controller_no_input_no_capture_no_model_"
    "no_second_runner_v0_1"
)

_ALLOWED_KINDS = frozenset({BEHAVIOR_PROFILE_RESOURCE_TYPE, ROUTE_PROFILE_RESOURCE_TYPE})
SELECTION_MODE_MOST_SPECIFIC = "most_specific_per_kind"
SELECTION_MODE_ALL_MATCHING_STAR = "all_matching_star"
_ALLOWED_SELECTION_MODES = frozenset({
    SELECTION_MODE_MOST_SPECIFIC,
    SELECTION_MODE_ALL_MATCHING_STAR,
})
_SUBSCRIPTION_OPTION_KEYS = frozenset({
    "binding_id",
    "role",
    "channel",
    "max_priority",
    "max_preempt_tier",
    "cooldown_ms",
    "budget_cap",
    "learnable",
    "priority",
    "scope",
    "enabled",
})
_FORBIDDEN_KEYS = frozenset({
    "executor_ref", "executor_id", "executor_kind", "task_type", "controller_ref", "controller_id",
    "controller_kind", "input", "input_backend", "input_transport", "output_transport", "capture",
    "capture_backend", "capture_source", "window_handle", "hwnd", "callable", "module", "python",
    "code", "shell", "command", "authorization_token", "approval_token", "model_path", "artifact_path",
    "model_resource_id",
})

DEFAULT_DECISION_PROFILE_STACK = {
    "schema_version": DECISION_PROFILE_STACK_SCHEMA,
    "stack_id": "decision_profile_stack:new",
    "display_name": "",
    "scope": {},
    "selection_mode": "most_specific_per_kind",
    "profile_bindings": [
        {
            "binding_id": "behavior:default",
            "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE,
            "profile_resource_id": "behavior_profile:new",
            "scope": {"scene_id": "*"},
            "priority": 0,
            "enabled": True,
        },
        {
            "binding_id": "route:default",
            "profile_kind": ROUTE_PROFILE_RESOURCE_TYPE,
            "profile_resource_id": "route_profile:new",
            "scope": {"scene_id": "*"},
            "priority": 0,
            "enabled": True,
        },
    ],
}


def _assert_no_authority(value: Any, path: str = "") -> None:
    if isinstance(value, Mapping):
        for raw_key, item in value.items():
            key = str(raw_key)
            child = f"{path}.{key}" if path else key
            if key in _FORBIDDEN_KEYS:
                raise ValueError(f"decision_profile_stack contains forbidden authority field {child!r}")
            _assert_no_authority(item, child)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_authority(item, f"{path}[{index}]")


def _normalize_scope(value: Any, *, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be an object")
    result: dict[str, Any] = {}
    for raw_key, raw_value in value.items():
        key = str(raw_key or "").strip()
        if not key:
            raise ValueError(f"{field_name} keys must be non-empty")
        if isinstance(raw_value, (Mapping, list, tuple, set)):
            raise ValueError(f"{field_name}[{key!r}] must be scalar")
        result[key] = raw_value
    return result


def normalize_decision_subscription_options(
    raw: Any,
    *,
    path: str = "binding_options",
) -> dict[str, Any]:
    """Validate and normalize concise static E-Marker options on a decision subscription.

    Only non-authoritative coordination bounds (channel, role, priority/preempt
    caps, cooldown, budget, learnable flag) are admitted. Execution, input,
    capture, or model authority keys are rejected fail-closed.
    """

    if raw in (None, ""):
        return {}
    if not isinstance(raw, Mapping):
        raise TypeError(f"{path} must be an object")
    _assert_no_authority(raw, path)
    unknown = set(raw) - _SUBSCRIPTION_OPTION_KEYS
    if unknown:
        raise ValueError(
            f"{path} contains unsupported fields: " + ", ".join(sorted(str(item) for item in unknown))
        )
    normalized: dict[str, Any] = {}
    if "binding_id" in raw and raw["binding_id"] not in (None, ""):
        bid = str(raw["binding_id"]).strip()
        if not bid:
            raise ValueError(f"{path}.binding_id must be non-empty")
        normalized["binding_id"] = bid
    if "role" in raw and raw["role"] not in (None, ""):
        normalized["role"] = str(raw["role"]).strip()
    if "channel" in raw and raw["channel"] not in (None, ""):
        normalized["channel"] = str(raw["channel"]).strip()
    if "max_priority" in raw and raw["max_priority"] is not None:
        if isinstance(raw["max_priority"], bool) or not isinstance(raw["max_priority"], int):
            raise ValueError(f"{path}.max_priority must be an int")
        normalized["max_priority"] = int(raw["max_priority"])
    if "max_preempt_tier" in raw and raw["max_preempt_tier"] is not None:
        if isinstance(raw["max_preempt_tier"], bool) or not isinstance(raw["max_preempt_tier"], int) or int(raw["max_preempt_tier"]) < 0:
            raise ValueError(f"{path}.max_preempt_tier must be a non-negative int")
        normalized["max_preempt_tier"] = int(raw["max_preempt_tier"])
    if "cooldown_ms" in raw and raw["cooldown_ms"] is not None:
        if isinstance(raw["cooldown_ms"], bool) or not isinstance(raw["cooldown_ms"], int) or int(raw["cooldown_ms"]) < 0:
            raise ValueError(f"{path}.cooldown_ms must be a non-negative int")
        normalized["cooldown_ms"] = int(raw["cooldown_ms"])
    if "budget_cap" in raw and raw["budget_cap"] is not None:
        if isinstance(raw["budget_cap"], bool) or not isinstance(raw["budget_cap"], int) or int(raw["budget_cap"]) < 1:
            raise ValueError(f"{path}.budget_cap must be a positive int")
        normalized["budget_cap"] = int(raw["budget_cap"])
    if "learnable" in raw and raw["learnable"] is not None:
        normalized["learnable"] = bool(raw["learnable"])
    if "priority" in raw and raw["priority"] is not None:
        if isinstance(raw["priority"], bool) or not isinstance(raw["priority"], int):
            raise ValueError(f"{path}.priority must be an int")
        normalized["priority"] = int(raw["priority"])
    if "scope" in raw and raw["scope"] is not None:
        normalized["scope"] = _normalize_scope(raw["scope"], field_name=f"{path}.scope")
    if "enabled" in raw and raw["enabled"] is not None:
        normalized["enabled"] = bool(raw["enabled"])
    return normalized


def normalize_portfolio_weight_overrides(
    raw: Any,
    *,
    path: str = "portfolio_weight_overrides",
) -> dict[str, float]:
    if raw in (None, ""):
        return {}
    if not isinstance(raw, Mapping):
        raise TypeError(f"{path} must be an object")
    _assert_no_authority(raw, path)
    result: dict[str, float] = {}
    for raw_key, raw_val in raw.items():
        key = str(raw_key or "").strip()
        if not key:
            raise ValueError(f"{path} keys must be non-empty")
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
            raise ValueError(f"{path}[{key!r}] must be a finite number")
        result[key] = float(raw_val)
    return result


def is_synthetic_orchestrator_scene(scene: Any) -> bool:
    """Return True when a SceneState is a synthetic Runner stage context, not real observation."""

    if not isinstance(scene, Mapping):
        return False
    if scene.get("synthetic_orchestrator_context") is True:
        return True
    perception = scene.get("perception")
    frame_manifest = perception.get("frame_manifest") if isinstance(perception, Mapping) else None
    if isinstance(frame_manifest, Mapping) and (
        str(frame_manifest.get("provider_id", "") or "") == "orchestrator_stage_context"
        or str(frame_manifest.get("backend_id", "") or "") == "runner_state_machine"
    ):
        return True
    facts = scene.get("facts")
    has_obs_manifest = isinstance(perception, Mapping) and bool(perception.get("observation_manifest"))
    if (
        not has_obs_manifest
        and isinstance(facts, Mapping)
        and facts.get("orchestrator_stage_ready") is True
        and str(scene.get("scene_id", "") or "") == "orchestrator_stage"
        and not list(scene.get("entities", []) or [])
    ):
        return True
    return False


@dataclass(frozen=True, slots=True)
class DecisionProfileStack:
    stack_id: str
    profile_bindings: tuple[dict[str, Any], ...]
    display_name: str = ""
    scope: dict[str, Any] | None = None
    selection_mode: str = SELECTION_MODE_MOST_SPECIFIC
    require_real_observation: bool = False
    portfolio_weight_overrides: dict[str, float] | None = None
    min_bid_utility: float | None = None
    schema_version: str = DECISION_PROFILE_STACK_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DecisionProfileStack":
        if not isinstance(value, Mapping):
            raise TypeError("decision_profile_stack must be an object")
        allowed = {
            "schema_version",
            "stack_id",
            "display_name",
            "scope",
            "selection_mode",
            "require_real_observation",
            "portfolio_weight_overrides",
            "min_bid_utility",
            "profile_bindings",
        }
        unknown = set(value) - allowed
        if unknown:
            raise ValueError("decision_profile_stack contains unsupported fields: " + ", ".join(sorted(map(str, unknown))))
        schema = str(value.get("schema_version", DECISION_PROFILE_STACK_SCHEMA) or DECISION_PROFILE_STACK_SCHEMA)
        if schema != DECISION_PROFILE_STACK_SCHEMA:
            raise ValueError(f"decision_profile_stack.schema_version must equal {DECISION_PROFILE_STACK_SCHEMA!r}")
        stack_id = str(value.get("stack_id", "") or "").strip()
        if not stack_id:
            raise ValueError("decision_profile_stack.stack_id is required")
        selection_mode = str(value.get("selection_mode", SELECTION_MODE_MOST_SPECIFIC) or SELECTION_MODE_MOST_SPECIFIC)
        if selection_mode not in _ALLOWED_SELECTION_MODES:
            raise ValueError(
                "decision_profile_stack.selection_mode must be one of "
                + ", ".join(sorted(_ALLOWED_SELECTION_MODES))
            )
        require_real_obs = bool(
            value.get(
                "require_real_observation",
                selection_mode == SELECTION_MODE_ALL_MATCHING_STAR,
            )
        )
        weight_overrides = normalize_portfolio_weight_overrides(
            value.get("portfolio_weight_overrides"),
            path="decision_profile_stack.portfolio_weight_overrides",
        )
        raw_min_bid = value.get("min_bid_utility")
        min_bid_utility: float | None = None
        if raw_min_bid is not None:
            if isinstance(raw_min_bid, bool) or not isinstance(raw_min_bid, (int, float)) or not math.isfinite(float(raw_min_bid)):
                raise ValueError("decision_profile_stack.min_bid_utility must be a finite number")
            min_bid_utility = float(raw_min_bid)
        scope = _normalize_scope(value.get("scope", {}), field_name="decision_profile_stack.scope")
        raw_bindings = value.get("profile_bindings", [])
        if not isinstance(raw_bindings, list) or not raw_bindings:
            raise ValueError("decision_profile_stack.profile_bindings must be a non-empty list")
        bindings: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, raw in enumerate(raw_bindings):
            if not isinstance(raw, Mapping):
                raise TypeError(f"decision_profile_stack.profile_bindings[{index}] must be an object")
            allowed_binding = {
                "binding_id",
                "profile_kind",
                "profile_resource_id",
                "scope",
                "priority",
                "enabled",
                "binding_options",
            }
            unknown_binding = set(raw) - allowed_binding
            if unknown_binding:
                raise ValueError(
                    f"decision_profile_stack.profile_bindings[{index}] contains unsupported fields: "
                    + ", ".join(sorted(map(str, unknown_binding)))
                )
            binding_id = str(raw.get("binding_id", "") or "").strip()
            if not binding_id or binding_id in seen:
                raise ValueError("decision_profile_stack binding_id values must be unique non-empty strings")
            seen.add(binding_id)
            kind = str(raw.get("profile_kind", "") or "").strip()
            if kind not in _ALLOWED_KINDS:
                raise ValueError(f"decision_profile_stack binding {binding_id!r} has unsupported profile_kind {kind!r}")
            profile_resource_id = str(raw.get("profile_resource_id", "") or "").strip()
            if not profile_resource_id:
                raise ValueError(f"decision_profile_stack binding {binding_id!r} profile_resource_id is required")
            sub_options = normalize_decision_subscription_options(
                raw.get("binding_options"),
                path=f"profile_bindings[{index}].binding_options",
            )
            binding_row: dict[str, Any] = {
                "binding_id": binding_id,
                "profile_kind": kind,
                "profile_resource_id": profile_resource_id,
                "scope": _normalize_scope(raw.get("scope", {}), field_name=f"profile_bindings[{index}].scope"),
                "priority": int(raw.get("priority", 0) or 0),
                "enabled": bool(raw.get("enabled", True)),
            }
            if sub_options:
                binding_row["binding_options"] = sub_options
            bindings.append(binding_row)
        _assert_no_authority(value)
        return cls(
            stack_id=stack_id,
            display_name=str(value.get("display_name", "") or ""),
            scope=scope,
            selection_mode=selection_mode,
            require_real_observation=require_real_obs,
            portfolio_weight_overrides=weight_overrides,
            min_bid_utility=min_bid_utility,
            profile_bindings=tuple(bindings),
            schema_version=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "stack_id": self.stack_id,
            "display_name": self.display_name,
            "scope": dict(self.scope or {}),
            "selection_mode": self.selection_mode,
            "profile_bindings": [deepcopy(item) for item in self.profile_bindings],
        }
        if self.require_real_observation or self.selection_mode == SELECTION_MODE_ALL_MATCHING_STAR:
            payload["require_real_observation"] = bool(self.require_real_observation)
        if self.portfolio_weight_overrides:
            payload["portfolio_weight_overrides"] = dict(self.portfolio_weight_overrides)
        if self.min_bid_utility is not None:
            payload["min_bid_utility"] = float(self.min_bid_utility)
        return payload


@dataclass(frozen=True, slots=True)
class ResolvedDecisionProfileStackResource:
    resource_id: str
    stack_id: str
    value: dict[str, Any]


class DecisionProfileStackResourceError(ValueError):
    pass


def parse_decision_profile_stack_resource(resource: "BlueprintV2Resource") -> ResolvedDecisionProfileStackResource:
    if str(resource.resource_type) != DECISION_PROFILE_STACK_RESOURCE_TYPE:
        raise DecisionProfileStackResourceError(
            f"DECISION_PROFILE_STACK_TYPE_MISMATCH: resource {resource.id!r} must be {DECISION_PROFILE_STACK_RESOURCE_TYPE}"
        )
    try:
        parsed = DecisionProfileStack.from_dict(dict(resource.value) if isinstance(resource.value, Mapping) else resource.value)
    except (TypeError, ValueError) as exc:
        raise DecisionProfileStackResourceError(f"DECISION_PROFILE_STACK_SCHEMA_INVALID: resource {resource.id!r}: {exc}") from exc
    return ResolvedDecisionProfileStackResource(str(resource.id), parsed.stack_id, parsed.to_dict())


def _resource_index(project: "BlueprintV2Project") -> dict[str, "BlueprintV2Resource"]:
    result: dict[str, "BlueprintV2Resource"] = {}
    for resource in project.resources:
        result[str(resource.id)] = resource
        if str(resource.resource_type) == DECISION_PROFILE_STACK_RESOURCE_TYPE and isinstance(resource.value, Mapping):
            stack_id = str(resource.value.get("stack_id", "") or "").strip()
            if stack_id:
                result.setdefault(stack_id, resource)
    return result


def resolve_decision_profile_stack_resource(project: "BlueprintV2Project", ref: str) -> ResolvedDecisionProfileStackResource:
    resource = _resource_index(project).get(str(ref or "").strip())
    if resource is None:
        raise DecisionProfileStackResourceError(f"DECISION_PROFILE_STACK_NOT_FOUND: {ref!r}")
    return parse_decision_profile_stack_resource(resource)


def _merge_scopes(profile_scope: Mapping[str, Any], binding_scope: Mapping[str, Any], *, binding_id: str) -> dict[str, Any]:
    merged = dict(profile_scope)
    for key, expected in binding_scope.items():
        if key in merged and merged[key] != "*" and expected != "*" and merged[key] != expected:
            raise DecisionProfileStackResourceError(
                f"DECISION_PROFILE_STACK_SCOPE_CONFLICT: binding {binding_id!r} conflicts on {key!r}"
            )
        if expected != "*" or key not in merged:
            merged[key] = expected
    return merged


def compile_decision_profile_stack_bindings(project: "BlueprintV2Project", stack_value: Mapping[str, Any]) -> list[dict[str, Any]]:
    compiled: list[dict[str, Any]] = []
    for raw in stack_value.get("profile_bindings", []) or []:
        binding = dict(raw)
        if not bool(binding.get("enabled", True)):
            continue
        kind = str(binding.get("profile_kind", "") or "")
        ref = str(binding.get("profile_resource_id", "") or "")
        if kind == BEHAVIOR_PROFILE_RESOURCE_TYPE:
            resolved = resolve_behavior_profile_resource(project, ref)
            payload = dict(resolved.value)
            contract = BEHAVIOR_PROFILE_CONTRACT
            profile_id = resolved.profile_id
        elif kind == ROUTE_PROFILE_RESOURCE_TYPE:
            resolved = resolve_route_profile_resource(project, ref)
            payload = dict(resolved.value)
            contract = ROUTE_PROFILE_CONTRACT
            profile_id = resolved.profile_id
        else:
            raise DecisionProfileStackResourceError(f"unsupported profile_kind {kind!r}")
        effective_scope = _merge_scopes(
            dict(payload.get("scope", {}) or {}),
            dict(binding.get("scope", {}) or {}),
            binding_id=str(binding.get("binding_id", "") or ""),
        )
        sub_options = normalize_decision_subscription_options(
            binding.get("binding_options"),
            path=f"profile_bindings[{binding.get('binding_id', '')}].binding_options",
        )
        compiled_row: dict[str, Any] = {
            "binding_id": str(binding.get("binding_id", "") or ""),
            "profile_kind": kind,
            "profile_id": profile_id,
            "profile_contract": contract,
            "profile_scope": dict(payload.get("scope", {}) or {}),
            "binding_scope": dict(binding.get("scope", {}) or {}),
            "effective_scope": effective_scope,
            "priority": int(binding.get("priority", 0) or 0),
            "profile_payload": payload,
        }
        if sub_options:
            compiled_row["binding_options"] = sub_options
        compiled.append(compiled_row)
    return compiled


def compile_decision_profile_stack_star_subscriptions(
    project: "BlueprintV2Project",
    *,
    node_id: str,
    existing_bindings: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> list[dict[str, Any]]:
    """Compile enabled star-topology ``behavior_profiles`` resource edges for one hub node.

    Each enabled ``resource`` edge into ``dst_port='behavior_profiles'`` attaches one
    read-only BehaviorProfile with its static E-Marker ``binding_options``. Disabled
    edges are explicitly excluded, and duplicate ``binding_id`` values fail closed.
    """

    seen_ids = {str(item.get("binding_id", "") or "") for item in existing_bindings if isinstance(item, Mapping)}
    nodes_by_id = {str(n.id): n for n in list(getattr(project, "nodes", []) or [])}
    compiled: list[dict[str, Any]] = []
    for edge in list(getattr(project, "edges", []) or []):
        if str(getattr(edge, "kind", "")) != "resource":
            continue
        if str(getattr(edge, "dst_node", "")) != str(node_id):
            continue
        if str(getattr(edge, "dst_port", "")) != "behavior_profiles":
            continue
        if not bool(getattr(edge, "enabled", True)):
            continue
        raw_options = dict(getattr(edge, "binding_options", {}) or {})
        sub_options = normalize_decision_subscription_options(
            raw_options,
            path=f"edge[{edge.id}].binding_options",
        )
        if sub_options.get("enabled") is False:
            continue
        src_node = nodes_by_id.get(str(edge.src_node))
        if src_node is not None and not bool(getattr(src_node, "enabled", True)):
            continue
        resource_ref = (
            str(dict(getattr(src_node, "params", {}) or {}).get("resource_id", "") or "").strip()
            if src_node is not None
            else str(edge.src_node)
        )
        if not resource_ref:
            raise DecisionProfileStackResourceError(
                f"DECISION_PROFILE_STACK_SUBSCRIPTION_RESOURCE_MISSING: edge {edge.id!r}"
            )
        resolved = resolve_behavior_profile_resource(project, resource_ref)
        payload = dict(resolved.value)
        binding_id = str(
            sub_options.get("binding_id")
            or sub_options.get("role")
            or f"sub:{edge.id}:{resolved.profile_id}"
        ).strip()
        if not binding_id or binding_id in seen_ids:
            raise DecisionProfileStackResourceError(
                f"DECISION_PROFILE_STACK_DUPLICATE_SUBSCRIPTION_ID: {binding_id!r}"
            )
        seen_ids.add(binding_id)
        binding_scope = dict(sub_options.get("scope", {}) or {})
        effective_scope = _merge_scopes(
            dict(payload.get("scope", {}) or {}),
            binding_scope,
            binding_id=binding_id,
        )
        row: dict[str, Any] = {
            "binding_id": binding_id,
            "profile_kind": BEHAVIOR_PROFILE_RESOURCE_TYPE,
            "profile_id": resolved.profile_id,
            "profile_contract": BEHAVIOR_PROFILE_CONTRACT,
            "profile_scope": dict(payload.get("scope", {}) or {}),
            "binding_scope": binding_scope,
            "effective_scope": effective_scope,
            "priority": int(sub_options.get("priority", 0) or 0),
            "profile_payload": payload,
            "subscription_edge_id": str(edge.id),
        }
        if sub_options:
            row["binding_options"] = sub_options
        compiled.append(row)
    return compiled


def validate_project_decision_profile_stack_resources(project: "BlueprintV2Project") -> list[str]:
    errors: list[str] = []
    node_spec_by_id = {str(node.id): str(node.spec) for node in project.nodes}
    for edge in list(getattr(project, "edges", []) or []):
        if not bool(getattr(edge, "enabled", True)):
            continue
        if str(getattr(edge, "kind", "")) == "resource" and str(getattr(edge, "dst_port", "")) == "behavior_profiles":
            dst_spec = node_spec_by_id.get(str(edge.dst_node), "")
            if dst_spec != "orchestrator.contextual_decision_profile_stack":
                errors.append(
                    f"DECISION_STAR_TOPOLOGY_VIOLATION: edge {edge.id!r} targets {edge.dst_node!r} "
                    f"({dst_spec or 'unknown'}); behavior_profiles subscriptions must terminate at a coordinator hub"
                )
        if (
            str(getattr(edge, "kind", "")) == "resource"
            and node_spec_by_id.get(str(edge.src_node), "") == "orchestrator.behavior_profile"
            and node_spec_by_id.get(str(edge.dst_node), "") == "orchestrator.behavior_profile"
        ):
            errors.append(
                f"DECISION_STAR_TOPOLOGY_VIOLATION: edge {edge.id!r} links behavior_profile nodes directly; "
                "peer-to-peer cerebellum links are prohibited"
            )
    for resource in project.resources:
        if str(resource.resource_type) != DECISION_PROFILE_STACK_RESOURCE_TYPE:
            continue
        try:
            parsed = parse_decision_profile_stack_resource(resource)
            compile_decision_profile_stack_bindings(project, parsed.value)
        except (DecisionProfileStackResourceError, ValueError, TypeError) as exc:
            errors.append(str(exc))
    from automation_studio.io_transport_resources import bound_project_resource

    for node in project.nodes:
        if str(node.spec) != "orchestrator.contextual_decision_profile_stack":
            continue
        existing: list[dict[str, Any]] = []
        ref = str(dict(node.params or {}).get("decision_profile_stack_id", "") or "").strip()
        try:
            bound_stack = bound_project_resource(
                project,
                node_id=str(node.id),
                port_name="decision_profile_stack",
                expected_resource_type=DECISION_PROFILE_STACK_RESOURCE_TYPE,
            )
            if bound_stack is not None:
                ref = str(bound_stack.id)
        except Exception as exc:
            errors.append(f"node {node.id}: decision_profile_stack: {exc}")
            ref = ""
        if ref:
            try:
                parsed = resolve_decision_profile_stack_resource(project, ref)
                existing = compile_decision_profile_stack_bindings(project, parsed.value)
            except (DecisionProfileStackResourceError, ValueError, TypeError) as exc:
                errors.append(f"node {node.id}: decision_profile_stack_id: {exc}")
        try:
            compile_decision_profile_stack_star_subscriptions(
                project, node_id=str(node.id), existing_bindings=existing
            )
        except (DecisionProfileStackResourceError, ValueError, TypeError) as exc:
            errors.append(f"node {node.id}: behavior_profiles: {exc}")
    return errors


def _scene_context(scene: Mapping[str, Any]) -> dict[str, Any]:
    context: dict[str, Any] = {}
    nested = scene.get("scene_context")
    if isinstance(nested, Mapping):
        context.update(dict(nested))
    for key in ("game_id", "project_id", "dungeon_id", "scene_id", "room_id", "phase_id", "ui_state", "scene_state"):
        if key in scene and scene.get(key) not in (None, ""):
            context[key] = scene.get(key)
    return context


def _scope_matches(scope: Mapping[str, Any], context: Mapping[str, Any]) -> bool:
    for key, expected in scope.items():
        if expected == "*":
            continue
        if key not in context or context.get(key) != expected:
            return False
    return True


def _specificity(scope: Mapping[str, Any]) -> int:
    return sum(1 for value in scope.values() if value != "*")


def _selected_bindings(
    compiled_bindings: list[dict[str, Any]],
    context: Mapping[str, Any],
    *,
    selection_mode: str = SELECTION_MODE_MOST_SPECIFIC,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    selected: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    mode = str(selection_mode or SELECTION_MODE_MOST_SPECIFIC)
    if mode == SELECTION_MODE_ALL_MATCHING_STAR:
        ordered_all = sorted(
            compiled_bindings,
            key=lambda item: (
                -_specificity(item.get("effective_scope", {})),
                -int(item.get("priority", 0) or 0),
                str(item.get("binding_id", "")),
            ),
        )
        for item in ordered_all:
            matched = _scope_matches(item.get("effective_scope", {}), context)
            if matched:
                selected.append(item)
            decisions.append({
                "binding_id": str(item.get("binding_id", "")),
                "profile_kind": str(item.get("profile_kind", "")),
                "profile_id": str(item.get("profile_id", "")),
                "effective_scope": dict(item.get("effective_scope", {}) or {}),
                "matched": matched,
                "selected": matched,
                "specificity": _specificity(item.get("effective_scope", {})),
                "priority": int(item.get("priority", 0) or 0),
                "selection_mode": mode,
            })
        return selected, decisions
    for kind in (BEHAVIOR_PROFILE_RESOURCE_TYPE, ROUTE_PROFILE_RESOURCE_TYPE):
        matches = [item for item in compiled_bindings if item.get("profile_kind") == kind and _scope_matches(item.get("effective_scope", {}), context)]
        matches.sort(key=lambda item: (-_specificity(item.get("effective_scope", {})), -int(item.get("priority", 0) or 0), str(item.get("binding_id", ""))))
        winner = matches[0] if matches else None
        if winner is not None:
            selected.append(winner)
        for item in [x for x in compiled_bindings if x.get("profile_kind") == kind]:
            decisions.append({
                "binding_id": str(item.get("binding_id", "")),
                "profile_kind": kind,
                "profile_id": str(item.get("profile_id", "")),
                "effective_scope": dict(item.get("effective_scope", {}) or {}),
                "matched": item in matches,
                "selected": item is winner,
                "specificity": _specificity(item.get("effective_scope", {})),
                "priority": int(item.get("priority", 0) or 0),
                "selection_mode": mode,
            })
    return selected, decisions


def _namespace_candidates(candidates: list[dict[str, Any]], binding: Mapping[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    binding_id = str(binding.get("binding_id", "") or "")
    profile_id = str(binding.get("profile_id", "") or "")
    kind = str(binding.get("profile_kind", "") or "")
    sub_options = dict(binding.get("binding_options", {}) or {})
    max_priority = sub_options.get("max_priority")
    channel = str(sub_options.get("channel", "") or "")
    role = str(sub_options.get("role", "") or "")
    edge_id = str(binding.get("subscription_edge_id", "") or "")
    for raw in candidates:
        item = deepcopy(dict(raw))
        original = str(item.get("candidate_id", "") or "")
        namespaced_id = f"{binding_id}:{original}" if original else f"{binding_id}:candidate"
        item["candidate_id"] = namespaced_id
        raw_dedupe = str(item.get("dedupe_key", "") or "")
        if not raw_dedupe or raw_dedupe == original:
            item["dedupe_key"] = namespaced_id
            if "stable_key" in item:
                item["stable_key"] = namespaced_id
        clamped = False
        if isinstance(max_priority, int) and not isinstance(max_priority, bool):
            current_prio = int(item.get("priority", 0) or 0)
            if current_prio > max_priority:
                item["priority"] = max_priority
                clamped = True
        payload = dict(item.get("payload", {}) or {})
        payload.update({
            "decision_profile_binding_id": binding_id,
            "decision_profile_kind": kind,
            "decision_profile_id": profile_id,
        })
        if channel:
            payload["decision_channel"] = channel
        if role:
            payload["decision_role"] = role
        if "max_preempt_tier" in sub_options:
            payload["decision_max_preempt_tier"] = int(sub_options["max_preempt_tier"])
        if "learnable" in sub_options:
            payload["decision_learnable"] = bool(sub_options["learnable"])
        if edge_id:
            payload["decision_subscription_edge_id"] = edge_id
        if clamped:
            payload["priority_clamped_by_subscription"] = True
        item["payload"] = payload
        result.append(item)
    return result


def build_decision_profile_stack_revalidation_context(
    stack_payload: Mapping[str, Any],
    *,
    stack_id: str = "",
    source_node_id: str = "",
    channel_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a data-only exact-pre-issue revalidation context.

    The payload is the compiler-materialized DecisionProfileStack.  It contains
    only BehaviorProfile/RouteProfile policy data and cannot own execution,
    controller, input, capture, model or Runner authority.
    """

    payload = deepcopy(dict(stack_payload)) if isinstance(stack_payload, Mapping) else {}
    _assert_no_authority(payload, "decision_profile_stack_revalidation_context.stack_payload")
    sanitized_channel_state: dict[str, dict[str, int]] = {}
    if isinstance(channel_state, Mapping):
        for raw_bid, raw_entry in channel_state.items():
            bid = str(raw_bid or "").strip()
            if not bid or not isinstance(raw_entry, Mapping):
                continue
            entry_clean: dict[str, int] = {}
            if isinstance(raw_entry.get("last_selected_ms"), int) and not isinstance(raw_entry.get("last_selected_ms"), bool):
                entry_clean["last_selected_ms"] = int(raw_entry["last_selected_ms"])
            if isinstance(raw_entry.get("selection_count"), int) and not isinstance(raw_entry.get("selection_count"), bool):
                entry_clean["selection_count"] = int(raw_entry["selection_count"])
            if entry_clean:
                sanitized_channel_state[bid] = entry_clean
    result: dict[str, Any] = {
        "schema_version": DECISION_PROFILE_STACK_REVALIDATION_SCHEMA,
        "contract": DECISION_PROFILE_STACK_REVALIDATION_CONTRACT,
        "evaluator_op": DECISION_PROFILE_STACK_OP,
        "decision_profile_stack_id": str(stack_id or payload.get("stack_id", "") or ""),
        "decision_profile_stack_payload": payload,
        "source_node_id": str(source_node_id or ""),
        "real_input": False,
        "runner_authority": False,
        "input_authority": False,
        "controller_authority": False,
    }
    if sanitized_channel_state:
        result["channel_state"] = sanitized_channel_state
    return result


def evaluate_contextual_decision_profile_stack(
    scene_state: Any,
    stack_payload: Mapping[str, Any],
    *,
    now_ms: int,
    strategy_utility_projector: "StrategyUtilityProjector | None" = None,
    require_strategy_projection: bool = False,
    channel_state: Mapping[str, Any] | None = None,
    portfolio_weight_overrides: Mapping[str, Any] | None = None,
    require_real_observation: bool | None = None,
) -> dict[str, Any]:
    if not isinstance(scene_state, dict):
        return {"ok": False, "scene_fresh": False, "outcome": "failure", "detail": "scene_state_must_be_dict", "candidates": [], "real_input": False}
    scene = dict(scene_state)
    selection_mode = str(
        stack_payload.get("selection_mode", SELECTION_MODE_MOST_SPECIFIC)
        or SELECTION_MODE_MOST_SPECIFIC
    )
    if selection_mode not in _ALLOWED_SELECTION_MODES:
        return {
            "ok": False, "scene_fresh": False, "outcome": "failure",
            "detail": f"unsupported_selection_mode:{selection_mode}",
            "candidates": [], "real_input": False,
        }
    effective_require_real = (
        bool(require_real_observation)
        if require_real_observation is not None
        else bool(
            stack_payload.get(
                "require_real_observation",
                selection_mode == SELECTION_MODE_ALL_MATCHING_STAR,
            )
        )
    )
    fresh, fresh_reason = _scene_is_fresh(scene, now_ms=int(now_ms))
    context = _scene_context(scene)
    stack_scope = dict(stack_payload.get("scope", {}) or {})
    if effective_require_real and is_synthetic_orchestrator_scene(scene):
        return {
            "ok": True, "scene_fresh": False, "outcome": "no_candidate",
            "detail": "synthetic_orchestrator_scene_rejected_for_real_observation",
            "context": context, "stack_scope": stack_scope, "selection_mode": selection_mode,
            "selected_bindings": [], "selection_decisions": [], "candidates": [], "real_input": False,
        }
    if not fresh:
        return {
            "ok": True, "scene_fresh": False, "outcome": "no_candidate", "detail": fresh_reason,
            "context": context, "stack_scope": stack_scope, "selection_mode": selection_mode,
            "selected_bindings": [], "selection_decisions": [], "candidates": [], "real_input": False,
        }
    if not _scope_matches(stack_scope, context):
        return {
            "ok": True, "scene_fresh": True, "outcome": "no_candidate", "detail": "stack_scope_mismatch",
            "context": context, "stack_scope": stack_scope, "selection_mode": selection_mode,
            "selected_bindings": [], "selection_decisions": [], "candidates": [], "real_input": False,
        }
    merged_overrides: dict[str, float] = {}
    stack_overrides = stack_payload.get("portfolio_weight_overrides")
    if isinstance(stack_overrides, Mapping):
        merged_overrides.update(normalize_portfolio_weight_overrides(stack_overrides))
    if isinstance(portfolio_weight_overrides, Mapping):
        merged_overrides.update(normalize_portfolio_weight_overrides(portfolio_weight_overrides))
    raw_min_bid = stack_payload.get("min_bid_utility")
    stack_min_bid: float | None = None
    if raw_min_bid is not None:
        if isinstance(raw_min_bid, bool) or not isinstance(raw_min_bid, (int, float)) or not math.isfinite(float(raw_min_bid)):
            return {
                "ok": False, "scene_fresh": True, "outcome": "failure",
                "detail": "stack_min_bid_utility_invalid",
                "context": context, "stack_scope": stack_scope, "selection_mode": selection_mode,
                "selected_bindings": [], "selection_decisions": [], "candidates": [], "real_input": False,
            }
        stack_min_bid = float(raw_min_bid)
    compiled = [dict(item) for item in stack_payload.get("compiled_profile_bindings", []) if isinstance(item, Mapping)]
    selected, decisions = _selected_bindings(compiled, context, selection_mode=selection_mode)
    candidates: list[dict[str, Any]] = []
    profile_results: list[dict[str, Any]] = []
    abstained_count = 0
    state_by_binding = dict(channel_state) if isinstance(channel_state, Mapping) else {}
    for binding in selected:
        binding_id = str(binding.get("binding_id", "") or "")
        kind = str(binding.get("profile_kind", ""))
        sub_options = dict(binding.get("binding_options", {}) or {})
        binding_runtime = dict(state_by_binding.get(binding_id, {}) or {}) if isinstance(state_by_binding.get(binding_id), Mapping) else {}
        cooldown_ms = int(sub_options.get("cooldown_ms", 0) or 0)
        budget_cap = sub_options.get("budget_cap")
        last_selected_ms = binding_runtime.get("last_selected_ms")
        selection_count = int(binding_runtime.get("selection_count", 0) or 0)
        if isinstance(budget_cap, int) and budget_cap > 0 and selection_count >= budget_cap:
            profile_results.append({
                "binding_id": binding_id,
                "profile_kind": kind,
                "profile_id": str(binding.get("profile_id", "")),
                "outcome": "skipped",
                "candidate_count": 0,
                "detail": "subscription_budget_exhausted",
            })
            continue
        if cooldown_ms > 0 and isinstance(last_selected_ms, int) and (int(now_ms) - last_selected_ms) < cooldown_ms:
            profile_results.append({
                "binding_id": binding_id,
                "profile_kind": kind,
                "profile_id": str(binding.get("profile_id", "")),
                "outcome": "skipped",
                "candidate_count": 0,
                "detail": "subscription_cooldown_active",
            })
            continue
        profile = dict(binding.get("profile_payload", {}) or {})
        allow_learnable = bool(sub_options.get("learnable", True))
        if kind == BEHAVIOR_PROFILE_RESOURCE_TYPE:
            evaluation = evaluate_declarative_candidate_rules(
                scene,
                list(profile.get("candidate_rules", []) or []),
                now_ms=int(now_ms),
                default_candidate_ttl_ms=int(profile.get("default_candidate_ttl_ms", 800) or 800),
                strategy_utility_projector=strategy_utility_projector,
                require_strategy_projection=require_strategy_projection,
                binding_id=binding_id,
                portfolio_weight_overrides=(merged_overrides if allow_learnable else None),
                default_abstain_below=stack_min_bid,
            ).to_dict()
            abstained_count += int(dict(evaluation.get("diagnostics", {}) or {}).get("abstained_candidate_count", 0) or 0)
            raw_candidates = [dict(item) for item in evaluation.get("candidates", []) or [] if isinstance(item, Mapping)]
        else:
            evaluation = evaluate_route_profile(
                scene,
                profile,
                now_ms=int(now_ms),
                strategy_utility_projector=strategy_utility_projector,
                require_strategy_projection=require_strategy_projection,
            )
            raw_candidates = [dict(item) for item in evaluation.get("candidates", []) or [] if isinstance(item, Mapping)]
            if stack_min_bid is not None:
                kept_route_candidates: list[dict[str, Any]] = []
                for rc in raw_candidates:
                    if float(rc.get("utility", 0) or 0) < stack_min_bid:
                        abstained_count += 1
                    else:
                        kept_route_candidates.append(rc)
                raw_candidates = kept_route_candidates
        candidates.extend(_namespace_candidates(raw_candidates, binding))
        prof_outcome = str(evaluation.get("outcome", ""))
        if kind != BEHAVIOR_PROFILE_RESOURCE_TYPE and not raw_candidates and prof_outcome == "candidates":
            prof_outcome = "no_candidate"
        profile_results.append({
            "binding_id": binding_id,
            "profile_kind": kind,
            "profile_id": str(binding.get("profile_id", "")),
            "outcome": prof_outcome,
            "candidate_count": len(raw_candidates),
            "detail": str(evaluation.get("detail", "")),
        })
    return {
        "ok": True,
        "scene_fresh": True,
        "outcome": "candidates" if candidates else "no_candidate",
        "detail": "contextual_profiles_evaluated" if selected else "no_matching_profile_binding",
        "context": context,
        "stack_scope": stack_scope,
        "selection_mode": selection_mode,
        "require_real_observation": effective_require_real,
        "min_bid_utility": stack_min_bid,
        "abstained_candidate_count": abstained_count,
        "selected_bindings": [
            {k: deepcopy(v) for k, v in item.items() if k != "profile_payload"}
            for item in selected
        ],
        "selection_decisions": decisions,
        "profile_results": profile_results,
        "candidates": candidates,
        "candidate_count": len(candidates),
        "real_input": False,
        "runner_authority": False,
        "input_authority": False,
        "controller_authority": False,
    }


__all__ = [
    "DECISION_PROFILE_STACK_RESOURCE_TYPE", "DECISION_PROFILE_STACK_SCHEMA", "DECISION_PROFILE_STACK_OP",
    "DECISION_PROFILE_STACK_REVALIDATION_SCHEMA", "DECISION_PROFILE_STACK_REVALIDATION_CONTRACT",
    "DECISION_PROFILE_STACK_CONTRACT", "DEFAULT_DECISION_PROFILE_STACK", "DecisionProfileStack",
    "SELECTION_MODE_MOST_SPECIFIC", "SELECTION_MODE_ALL_MATCHING_STAR",
    "DecisionProfileStackResourceError", "normalize_decision_subscription_options",
    "normalize_portfolio_weight_overrides", "is_synthetic_orchestrator_scene",
    "parse_decision_profile_stack_resource",
    "resolve_decision_profile_stack_resource", "compile_decision_profile_stack_bindings",
    "compile_decision_profile_stack_star_subscriptions",
    "validate_project_decision_profile_stack_resources", "build_decision_profile_stack_revalidation_context",
    "evaluate_contextual_decision_profile_stack",
]
