from __future__ import annotations

"""Saved RouteProfile resource and pure route-candidate evaluation.

Layer 6H completes the RouteProfile half of the ModelResource Stack M7 dry-run:
one fresh SceneState plus one saved route profile produces semantic navigation
``BehaviorIntentCandidate`` records.  The profile is data only.  It cannot own
an executor, controller, input/capture backend, model, Runner, or mutable route
session.
"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping, TYPE_CHECKING

from automation_studio.declarative_candidate_evaluator import (
    DeclarativeCandidateEvaluationResult,
    StrategyUtilityProjector,
    evaluate_declarative_candidate_rules,
)
from automation_studio.scene_condition_evaluator import _scene_is_fresh

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource


ROUTE_PROFILE_RESOURCE_TYPE = "route_profile"
ROUTE_PROFILE_SCHEMA = "route_profile_v0_1"
ROUTE_PROFILE_EVALUATION_SCHEMA = "route_profile_candidate_evaluation_result_v0_1"
ROUTE_PROFILE_CONTRACT = (
    "saved_route_profile_fresh_scenestate_to_semantic_navigation_candidate_"
    "linear_waypoint_path_fallback_recovery_readonly_no_executor_no_controller_"
    "no_input_no_capture_no_model_no_second_runner_v0_1"
)
ROUTE_PROFILE_EVALUATOR_OP = "route_profile_candidate_evaluator"

ROUTE_PROFILE_NOT_FOUND = "ROUTE_PROFILE_NOT_FOUND"
ROUTE_PROFILE_TYPE_MISMATCH = "ROUTE_PROFILE_TYPE_MISMATCH"
ROUTE_PROFILE_SCHEMA_INVALID = "ROUTE_PROFILE_SCHEMA_INVALID"

_FORBIDDEN_AUTHORITY_KEYS = frozenset({
    "executor_ref",
    "executor_id",
    "executor_kind",
    "task_type",
    "controller_ref",
    "controller_id",
    "controller_kind",
    "input_backend",
    "input_transport",
    "output_transport",
    "capture_backend",
    "capture_source",
    "window_handle",
    "hwnd",
    "callable",
    "module",
    "python",
    "code",
    "shell",
    "command",
    "authorization_token",
    "approval_token",
    "model_path",
    "artifact_path",
    "model_resource_id",
})

_ROUTE_ALLOWED_KEYS = frozenset({
    "route_id",
    "display_name",
    "enabled",
    "priority",
    "scope",
    "fallback_route_id",
    "recovery_waypoint_ids",
    "waypoints",
})

_WAYPOINT_ALLOWED_KEYS = frozenset({
    "waypoint_id",
    "x",
    "y",
    "arrival_radius_px",
    "intent_kind",
    "semantic_kind",
    "priority",
    "utility",
    "confidence",
    "ttl_ms",
    "interruptible",
    "payload",
    "deadline_at_monotonic_ms",
    "deadline_at_ms",
    "deadline_anchor_path",
    "deadline_anchor_required",
    "deadline_offset_ms",
    "deadline_in_ms",
    "strategy_decision_context",
    "strategy_utility_policy",
})


def _assert_no_authority_fields(value: Any, *, path: str = "") -> None:
    if isinstance(value, Mapping):
        for raw_key, item in value.items():
            key = str(raw_key)
            child = f"{path}.{key}" if path else key
            if key in _FORBIDDEN_AUTHORITY_KEYS:
                raise ValueError(f"RouteProfile contains forbidden authority field {child!r}")
            _assert_no_authority_fields(item, path=child)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_authority_fields(item, path=f"{path}[{index}]")


def _scalar_scope(raw: Any, *, path: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"{path} must be an object")
    result: dict[str, Any] = {}
    for raw_key, raw_value in raw.items():
        key = str(raw_key or "").strip()
        if not key:
            raise ValueError(f"{path} keys must be non-empty")
        if isinstance(raw_value, (Mapping, list, tuple, set)):
            raise ValueError(f"{path}[{key!r}] must be scalar")
        result[key] = raw_value
    _assert_no_authority_fields(result, path=path)
    return result


def _finite_number(value: Any, *, path: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{path} must be numeric")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{path} must be numeric") from exc
    if result != result or result in (float("inf"), float("-inf")):
        raise ValueError(f"{path} must be finite")
    return result


def _validate_waypoint(raw: Mapping[str, Any], *, route_id: str, index: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"route {route_id!r} waypoints[{index}] must be an object")
    value = deepcopy(dict(raw))
    unknown = set(value) - _WAYPOINT_ALLOWED_KEYS
    if unknown:
        raise ValueError(
            f"route {route_id!r} waypoints[{index}] contains unsupported fields: "
            + ", ".join(sorted(str(item) for item in unknown))
        )
    waypoint_id = str(value.get("waypoint_id", "") or "").strip()
    if not waypoint_id:
        raise ValueError(f"route {route_id!r} waypoints[{index}].waypoint_id is required")
    value["waypoint_id"] = waypoint_id
    value["x"] = _finite_number(value.get("x"), path=f"route {route_id!r} waypoint {waypoint_id!r}.x")
    value["y"] = _finite_number(value.get("y"), path=f"route {route_id!r} waypoint {waypoint_id!r}.y")
    radius = _finite_number(
        value.get("arrival_radius_px", 12.0),
        path=f"route {route_id!r} waypoint {waypoint_id!r}.arrival_radius_px",
    )
    if not 0.0 <= radius <= 10000.0:
        raise ValueError(f"route {route_id!r} waypoint {waypoint_id!r}.arrival_radius_px out of range")
    value["arrival_radius_px"] = radius
    intent_kind = str(value.get("intent_kind", "semantic.move_to") or "semantic.move_to").strip()
    if not intent_kind:
        raise ValueError(f"route {route_id!r} waypoint {waypoint_id!r}.intent_kind is required")
    value["intent_kind"] = intent_kind
    value["semantic_kind"] = str(value.get("semantic_kind", "navigation") or "navigation").strip() or "navigation"
    value["priority"] = int(value.get("priority", 20) or 0)
    value["utility"] = int(value.get("utility", 0) or 0)
    if "confidence" in value:
        confidence = _finite_number(value.get("confidence"), path=f"route {route_id!r} waypoint {waypoint_id!r}.confidence")
        if not 0.0 <= confidence <= 1.0:
            raise ValueError(f"route {route_id!r} waypoint {waypoint_id!r}.confidence out of range")
        value["confidence"] = confidence
    if "ttl_ms" in value:
        ttl = int(value.get("ttl_ms") or 0)
        if not 1 <= ttl <= 120000:
            raise ValueError(f"route {route_id!r} waypoint {waypoint_id!r}.ttl_ms out of range")
        value["ttl_ms"] = ttl
    if "payload" in value and not isinstance(value.get("payload"), Mapping):
        raise TypeError(f"route {route_id!r} waypoint {waypoint_id!r}.payload must be an object")
    _assert_no_authority_fields(value, path=f"routes[{route_id}].waypoints[{index}]")
    return value


def _validate_route(raw: Mapping[str, Any], *, index: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"RouteProfile routes[{index}] must be an object")
    value = deepcopy(dict(raw))
    unknown = set(value) - _ROUTE_ALLOWED_KEYS
    if unknown:
        raise ValueError(
            f"RouteProfile routes[{index}] contains unsupported fields: "
            + ", ".join(sorted(str(item) for item in unknown))
        )
    route_id = str(value.get("route_id", "") or "").strip()
    if not route_id:
        raise ValueError(f"RouteProfile routes[{index}].route_id is required")
    value["route_id"] = route_id
    value["display_name"] = str(value.get("display_name", "") or "")
    value["enabled"] = bool(value.get("enabled", True))
    value["priority"] = int(value.get("priority", 0) or 0)
    value["scope"] = _scalar_scope(value.get("scope", {}), path=f"RouteProfile route {route_id!r}.scope")
    value["fallback_route_id"] = str(value.get("fallback_route_id", "") or "").strip()
    raw_waypoints = value.get("waypoints", [])
    if not isinstance(raw_waypoints, list) or not raw_waypoints:
        raise ValueError(f"RouteProfile route {route_id!r}.waypoints must be a non-empty list")
    waypoints = [_validate_waypoint(item, route_id=route_id, index=i) for i, item in enumerate(raw_waypoints)]
    waypoint_ids = [item["waypoint_id"] for item in waypoints]
    if len(set(waypoint_ids)) != len(waypoint_ids):
        raise ValueError(f"RouteProfile route {route_id!r} waypoint_id values must be unique")
    value["waypoints"] = waypoints
    recovery = value.get("recovery_waypoint_ids", [])
    if recovery is None:
        recovery = []
    if not isinstance(recovery, list):
        raise TypeError(f"RouteProfile route {route_id!r}.recovery_waypoint_ids must be a list")
    recovery_ids = [str(item or "").strip() for item in recovery]
    if any(not item for item in recovery_ids):
        raise ValueError(f"RouteProfile route {route_id!r}.recovery_waypoint_ids cannot contain empty ids")
    unknown_recovery = sorted(set(recovery_ids) - set(waypoint_ids))
    if unknown_recovery:
        raise ValueError(
            f"RouteProfile route {route_id!r} recovery waypoint not found: {', '.join(unknown_recovery)}"
        )
    value["recovery_waypoint_ids"] = recovery_ids
    _assert_no_authority_fields(value, path=f"routes[{index}]")
    return value


@dataclass(frozen=True, slots=True)
class RouteProfile:
    profile_id: str
    routes: tuple[dict[str, Any], ...]
    display_name: str = ""
    scope: dict[str, Any] | None = None
    coordinate_space: str = "window_client"
    default_candidate_ttl_ms: int = 1000
    schema_version: str = ROUTE_PROFILE_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RouteProfile":
        if not isinstance(value, Mapping):
            raise TypeError("route_profile must be an object")
        allowed = {
            "schema_version",
            "profile_id",
            "display_name",
            "scope",
            "coordinate_space",
            "default_candidate_ttl_ms",
            "routes",
        }
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(
                "route_profile contains unsupported fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        schema = str(value.get("schema_version", ROUTE_PROFILE_SCHEMA) or ROUTE_PROFILE_SCHEMA)
        if schema != ROUTE_PROFILE_SCHEMA:
            raise ValueError(f"route_profile.schema_version must equal {ROUTE_PROFILE_SCHEMA!r}")
        profile_id = str(value.get("profile_id", "") or "").strip()
        if not profile_id:
            raise ValueError("route_profile.profile_id is required")
        display_name = str(value.get("display_name", "") or "")
        scope = _scalar_scope(value.get("scope", {}), path="route_profile.scope")
        coordinate_space = str(value.get("coordinate_space", "window_client") or "window_client").strip()
        if not coordinate_space:
            raise ValueError("route_profile.coordinate_space is required")
        ttl = int(value.get("default_candidate_ttl_ms", 1000) or 1000)
        if not 1 <= ttl <= 120000:
            raise ValueError("route_profile.default_candidate_ttl_ms must be between 1 and 120000")
        raw_routes = value.get("routes", [])
        if not isinstance(raw_routes, list) or not raw_routes:
            raise ValueError("route_profile.routes must be a non-empty list")
        routes = tuple(_validate_route(item, index=index) for index, item in enumerate(raw_routes))
        route_ids = [item["route_id"] for item in routes]
        if len(set(route_ids)) != len(route_ids):
            raise ValueError("route_profile route_id values must be unique")
        known = set(route_ids)
        for route in routes:
            fallback = str(route.get("fallback_route_id", "") or "")
            if fallback and fallback not in known:
                raise ValueError(
                    f"RouteProfile route {route['route_id']!r} fallback_route_id {fallback!r} was not found"
                )
            if fallback == route["route_id"]:
                raise ValueError(f"RouteProfile route {route['route_id']!r} cannot fallback to itself")
        _assert_no_authority_fields(value, path="route_profile")
        return cls(
            profile_id=profile_id,
            routes=routes,
            display_name=display_name,
            scope=scope,
            coordinate_space=coordinate_space,
            default_candidate_ttl_ms=ttl,
            schema_version=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "scope": dict(self.scope or {}),
            "coordinate_space": self.coordinate_space,
            "default_candidate_ttl_ms": int(self.default_candidate_ttl_ms),
            "routes": [deepcopy(item) for item in self.routes],
        }


@dataclass(frozen=True, slots=True)
class ResolvedRouteProfileResource:
    resource_id: str
    profile_id: str
    value: dict[str, Any]


class RouteProfileResourceError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


def parse_route_profile_resource(resource: "BlueprintV2Resource") -> ResolvedRouteProfileResource:
    if str(resource.resource_type) != ROUTE_PROFILE_RESOURCE_TYPE:
        raise RouteProfileResourceError(
            ROUTE_PROFILE_TYPE_MISMATCH,
            f"resource {resource.id!r} must be {ROUTE_PROFILE_RESOURCE_TYPE}",
        )
    if not isinstance(resource.value, Mapping):
        raise RouteProfileResourceError(
            ROUTE_PROFILE_SCHEMA_INVALID,
            f"resource {resource.id!r} value must be an object",
        )
    try:
        profile = RouteProfile.from_dict(dict(resource.value))
    except (TypeError, ValueError) as exc:
        raise RouteProfileResourceError(
            ROUTE_PROFILE_SCHEMA_INVALID,
            f"resource {resource.id!r}: {exc}",
        ) from exc
    return ResolvedRouteProfileResource(
        resource_id=str(resource.id),
        profile_id=profile.profile_id,
        value=profile.to_dict(),
    )


def _resource_index(project: "BlueprintV2Project") -> dict[str, "BlueprintV2Resource"]:
    result: dict[str, "BlueprintV2Resource"] = {}
    for resource in project.resources:
        result[str(resource.id)] = resource
        if str(resource.resource_type) != ROUTE_PROFILE_RESOURCE_TYPE:
            continue
        if isinstance(resource.value, Mapping):
            profile_id = str(resource.value.get("profile_id", "") or "").strip()
            if profile_id:
                result.setdefault(profile_id, resource)
    return result


def resolve_route_profile_resource(
    project: "BlueprintV2Project",
    profile_ref: str,
) -> ResolvedRouteProfileResource:
    reference = str(profile_ref or "").strip()
    resource = _resource_index(project).get(reference)
    if resource is None:
        raise RouteProfileResourceError(
            ROUTE_PROFILE_NOT_FOUND,
            f"route profile resource {reference!r} was not found",
        )
    if str(resource.resource_type) != ROUTE_PROFILE_RESOURCE_TYPE:
        raise RouteProfileResourceError(
            ROUTE_PROFILE_TYPE_MISMATCH,
            f"route profile resource {reference!r} must be {ROUTE_PROFILE_RESOURCE_TYPE}, actual={resource.resource_type}",
        )
    return parse_route_profile_resource(resource)


def validate_project_route_profile_resources(project: "BlueprintV2Project") -> list[str]:
    errors: list[str] = []
    for resource in project.resources:
        if str(resource.resource_type) != ROUTE_PROFILE_RESOURCE_TYPE:
            continue
        try:
            parse_route_profile_resource(resource)
        except RouteProfileResourceError as exc:
            errors.append(str(exc))
    for node in project.nodes:
        if str(node.spec) != "orchestrator.route_profile":
            continue
        profile_ref = str(dict(node.params or {}).get("route_profile_id", "") or "").strip()
        if profile_ref:
            try:
                resolve_route_profile_resource(project, profile_ref)
            except RouteProfileResourceError as exc:
                errors.append(f"node {node.id}: route_profile_id: {exc}")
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
    for raw_key, expected in scope.items():
        key = str(raw_key)
        if expected == "*":
            continue
        if key not in context:
            return False
        if context.get(key) != expected:
            return False
    return True


def _normalize_progress(scene: Mapping[str, Any]) -> dict[str, Any]:
    raw = scene.get("route_progress", {})
    if not isinstance(raw, Mapping):
        return {}
    completed = raw.get("completed_waypoint_ids", [])
    blocked = raw.get("blocked_waypoint_ids", [])
    return {
        "route_id": str(raw.get("route_id", "") or "").strip(),
        "completed_waypoint_ids": [str(item) for item in completed] if isinstance(completed, (list, tuple, set)) else [],
        "blocked_waypoint_ids": [str(item) for item in blocked] if isinstance(blocked, (list, tuple, set)) else [],
        "recovery_requested": bool(raw.get("recovery_requested", False)),
    }


def _select_route(
    profile: Mapping[str, Any],
    scene: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    context = _scene_context(scene)
    profile_scope = dict(profile.get("scope", {}) or {})
    if not _scope_matches(profile_scope, context):
        return None, "profile_scope_mismatch", {"context": context, "profile_scope": profile_scope}

    progress = _normalize_progress(scene)
    routes = [dict(item) for item in profile.get("routes", []) if isinstance(item, Mapping) and bool(item.get("enabled", True))]
    matching = [item for item in routes if _scope_matches(dict(item.get("scope", {}) or {}), context)]
    requested = str(progress.get("route_id", "") or "")
    if requested:
        exact = next((item for item in matching if str(item.get("route_id", "")) == requested), None)
        if exact is None:
            return None, "requested_route_unavailable", {
                "context": context,
                "requested_route_id": requested,
                "matching_route_ids": [str(item.get("route_id", "")) for item in matching],
            }
        return exact, "requested_route", {"context": context, "progress": progress}
    if not matching:
        return None, "no_scope_matching_route", {"context": context, "progress": progress}
    matching.sort(key=lambda item: (-int(item.get("priority", 0) or 0), str(item.get("route_id", ""))))
    return matching[0], "highest_priority_scope_match", {"context": context, "progress": progress}


def _next_waypoint(
    route: Mapping[str, Any],
    progress: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    completed = set(str(item) for item in progress.get("completed_waypoint_ids", []) or [])
    blocked = set(str(item) for item in progress.get("blocked_waypoint_ids", []) or [])
    waypoints = [dict(item) for item in route.get("waypoints", []) if isinstance(item, Mapping)]
    by_id = {str(item.get("waypoint_id", "")): item for item in waypoints}

    recovery_ids = set(str(item) for item in route.get("recovery_waypoint_ids", []) or [])
    if bool(progress.get("recovery_requested", False)):
        for waypoint_id in route.get("recovery_waypoint_ids", []) or []:
            key = str(waypoint_id)
            if key not in blocked and key in by_id:
                return by_id[key], "recovery_waypoint"

    for waypoint in waypoints:
        waypoint_id = str(waypoint.get("waypoint_id", ""))
        if waypoint_id in recovery_ids:
            continue
        if waypoint_id in completed or waypoint_id in blocked:
            continue
        return waypoint, "next_incomplete_waypoint"
    return None, "route_complete_or_blocked"


def _resolve_route_and_waypoint(
    profile: Mapping[str, Any],
    scene: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str, dict[str, Any]]:
    route, route_reason, diagnostics = _select_route(profile, scene)
    if route is None:
        return None, None, route_reason, diagnostics
    progress = _normalize_progress(scene)
    waypoint, waypoint_reason = _next_waypoint(route, progress)
    if waypoint is not None:
        diagnostics.update({
            "route_selection_reason": route_reason,
            "waypoint_selection_reason": waypoint_reason,
            "selected_route_id": str(route.get("route_id", "")),
            "fallback_used": False,
            "recovery_requested": bool(progress.get("recovery_requested", False)),
        })
        return route, waypoint, waypoint_reason, diagnostics

    fallback_id = str(route.get("fallback_route_id", "") or "")
    if fallback_id:
        routes = {str(item.get("route_id", "")): dict(item) for item in profile.get("routes", []) if isinstance(item, Mapping)}
        fallback = routes.get(fallback_id)
        if fallback is not None and bool(fallback.get("enabled", True)) and _scope_matches(
            dict(fallback.get("scope", {}) or {}), diagnostics.get("context", {})
        ):
            fallback_progress = dict(progress)
            fallback_progress["route_id"] = fallback_id
            fallback_waypoint, fallback_reason = _next_waypoint(fallback, fallback_progress)
            if fallback_waypoint is not None:
                diagnostics.update({
                    "route_selection_reason": route_reason,
                    "waypoint_selection_reason": fallback_reason,
                    "selected_route_id": fallback_id,
                    "fallback_from_route_id": str(route.get("route_id", "")),
                    "fallback_used": True,
                    "recovery_requested": bool(progress.get("recovery_requested", False)),
                })
                return fallback, fallback_waypoint, "fallback_waypoint", diagnostics

    diagnostics.update({
        "route_selection_reason": route_reason,
        "waypoint_selection_reason": waypoint_reason,
        "selected_route_id": str(route.get("route_id", "")),
        "fallback_used": False,
        "recovery_requested": bool(progress.get("recovery_requested", False)),
    })
    return route, None, waypoint_reason, diagnostics


def evaluate_route_profile(
    scene_state: Any,
    profile_payload: Mapping[str, Any],
    *,
    now_ms: int = 0,
    strategy_utility_projector: StrategyUtilityProjector | None = None,
    require_strategy_projection: bool = False,
) -> dict[str, Any]:
    if not isinstance(scene_state, Mapping):
        return {
            "ok": False,
            "scene_fresh": False,
            "outcome": "failure",
            "detail": "scene_state_must_be_dict",
            "candidates": [],
            "diagnostics": {"real_input": False, "malformed_scene_state": True},
            "schema_version": ROUTE_PROFILE_EVALUATION_SCHEMA,
            "contract": ROUTE_PROFILE_CONTRACT,
            "real_input": False,
        }
    try:
        profile = RouteProfile.from_dict(profile_payload).to_dict()
    except (TypeError, ValueError) as exc:
        return {
            "ok": False,
            "scene_fresh": False,
            "outcome": "failure",
            "detail": f"route_profile_invalid:{exc}",
            "candidates": [],
            "diagnostics": {"real_input": False, "malformed_route_profile": True},
            "schema_version": ROUTE_PROFILE_EVALUATION_SCHEMA,
            "contract": ROUTE_PROFILE_CONTRACT,
            "real_input": False,
        }
    scene = dict(scene_state)
    fresh, fresh_reason = _scene_is_fresh(scene, now_ms=int(now_ms))
    if not fresh:
        return {
            "ok": True,
            "scene_fresh": False,
            "outcome": "no_candidate",
            "detail": fresh_reason,
            "candidates": [],
            "diagnostics": {
                "real_input": False,
                "profile_id": profile["profile_id"],
                "candidate_count": 0,
                "business_route_names_hardcoded": False,
            },
            "schema_version": ROUTE_PROFILE_EVALUATION_SCHEMA,
            "contract": ROUTE_PROFILE_CONTRACT,
            "real_input": False,
        }

    route, waypoint, selection_reason, selection = _resolve_route_and_waypoint(profile, scene)
    if route is None or waypoint is None:
        return {
            "ok": True,
            "scene_fresh": True,
            "outcome": "route_complete" if route is not None else "no_candidate",
            "detail": selection_reason,
            "candidates": [],
            "diagnostics": {
                "real_input": False,
                "profile_id": profile["profile_id"],
                "candidate_count": 0,
                "coordinate_space": profile["coordinate_space"],
                "business_route_names_hardcoded": False,
                **selection,
            },
            "schema_version": ROUTE_PROFILE_EVALUATION_SCHEMA,
            "contract": ROUTE_PROFILE_CONTRACT,
            "real_input": False,
        }

    route_id = str(route.get("route_id", ""))
    waypoint_id = str(waypoint.get("waypoint_id", ""))
    target_identity = f"route_waypoint:{profile['profile_id']}:{route_id}:{waypoint_id}"
    payload = deepcopy(dict(waypoint.get("payload", {}) or {}))
    payload.update({
        "route_profile_id": profile["profile_id"],
        "route_id": route_id,
        "waypoint_id": waypoint_id,
        "position": {"x": float(waypoint["x"]), "y": float(waypoint["y"])},
        "arrival_radius_px": float(waypoint.get("arrival_radius_px", 12.0)),
        "coordinate_space": profile["coordinate_space"],
        "route_selection_reason": str(selection.get("route_selection_reason", "")),
        "waypoint_selection_reason": str(selection.get("waypoint_selection_reason", "")),
        "fallback_used": bool(selection.get("fallback_used", False)),
        "recovery_requested": bool(selection.get("recovery_requested", False)),
    })
    candidate_spec: dict[str, Any] = {
        "candidate_id": f"candidate:route:{profile['profile_id']}:{route_id}:{waypoint_id}:{scene.get('frame_id', 'frame:unknown')}",
        "intent_kind": str(waypoint.get("intent_kind", "semantic.move_to") or "semantic.move_to"),
        "semantic_kind": str(waypoint.get("semantic_kind", "navigation") or "navigation"),
        "priority": int(waypoint.get("priority", 20) or 0),
        "utility": int(waypoint.get("utility", 0) or 0),
        "ttl_ms": int(waypoint.get("ttl_ms", profile.get("default_candidate_ttl_ms", 1000)) or profile.get("default_candidate_ttl_ms", 1000)),
        "interruptible": bool(waypoint.get("interruptible", True)),
        "confidence": float(waypoint.get("confidence", 1.0) if waypoint.get("confidence") is not None else 1.0),
        "payload": payload,
        "dedupe_key": target_identity,
        "target_ref": {
            "semantic_kind": "navigation_waypoint",
            "route_profile_id": profile["profile_id"],
            "route_id": route_id,
            "waypoint_id": waypoint_id,
            "coordinate_space": profile["coordinate_space"],
            "position": {"x": float(waypoint["x"]), "y": float(waypoint["y"])},
            "arrival_radius_px": float(waypoint.get("arrival_radius_px", 12.0)),
        },
    }
    for optional in (
        "deadline_at_monotonic_ms",
        "deadline_at_ms",
        "deadline_anchor_path",
        "deadline_anchor_required",
        "deadline_offset_ms",
        "deadline_in_ms",
        "strategy_decision_context",
        "strategy_utility_policy",
    ):
        if optional in waypoint:
            candidate_spec[optional] = deepcopy(waypoint[optional])

    underlying: DeclarativeCandidateEvaluationResult = evaluate_declarative_candidate_rules(
        scene,
        [{"rule_id": f"route:{profile['profile_id']}:{route_id}:{waypoint_id}", "candidate": candidate_spec}],
        now_ms=int(now_ms),
        default_candidate_ttl_ms=int(profile.get("default_candidate_ttl_ms", 1000) or 1000),
        strategy_utility_projector=strategy_utility_projector,
        require_strategy_projection=bool(require_strategy_projection),
    )
    payload_result = underlying.to_dict()
    payload_result.update({
        "schema_version": ROUTE_PROFILE_EVALUATION_SCHEMA,
        "contract": ROUTE_PROFILE_CONTRACT,
        "route_profile_id": profile["profile_id"],
        "route_profile_scope": dict(profile.get("scope", {}) or {}),
        "coordinate_space": profile["coordinate_space"],
        "selected_route_id": route_id,
        "selected_waypoint_id": waypoint_id,
        "route_selection_reason": str(selection.get("route_selection_reason", "")),
        "waypoint_selection_reason": str(selection.get("waypoint_selection_reason", "")),
        "fallback_used": bool(selection.get("fallback_used", False)),
        "recovery_requested": bool(selection.get("recovery_requested", False)),
        "real_input": False,
    })
    diagnostics = dict(payload_result.get("diagnostics", {}) or {})
    diagnostics.update({
        "profile_id": profile["profile_id"],
        "selected_route_id": route_id,
        "selected_waypoint_id": waypoint_id,
        "coordinate_space": profile["coordinate_space"],
        "fallback_used": bool(selection.get("fallback_used", False)),
        "recovery_requested": bool(selection.get("recovery_requested", False)),
        "route_selection_reason": str(selection.get("route_selection_reason", "")),
        "waypoint_selection_reason": str(selection.get("waypoint_selection_reason", "")),
        "business_route_names_hardcoded": False,
        "route_progress_mutated": False,
        "input_authority": False,
        "runner_authority": False,
    })
    payload_result["diagnostics"] = diagnostics
    return payload_result


DEFAULT_ROUTE_PROFILE = {
    "schema_version": ROUTE_PROFILE_SCHEMA,
    "profile_id": "",
    "display_name": "",
    "scope": {},
    "coordinate_space": "window_client",
    "default_candidate_ttl_ms": 1000,
    "routes": [
        {
            "route_id": "main",
            "enabled": True,
            "priority": 0,
            "scope": {},
            "fallback_route_id": "",
            "recovery_waypoint_ids": [],
            "waypoints": [
                {
                    "waypoint_id": "wp_01",
                    "x": 0.0,
                    "y": 0.0,
                    "arrival_radius_px": 12.0,
                    "intent_kind": "semantic.move_to",
                    "semantic_kind": "navigation",
                    "priority": 20,
                    "utility": 0,
                }
            ],
        }
    ],
}


__all__ = [
    "ROUTE_PROFILE_RESOURCE_TYPE",
    "ROUTE_PROFILE_SCHEMA",
    "ROUTE_PROFILE_EVALUATION_SCHEMA",
    "ROUTE_PROFILE_CONTRACT",
    "ROUTE_PROFILE_EVALUATOR_OP",
    "ROUTE_PROFILE_NOT_FOUND",
    "ROUTE_PROFILE_TYPE_MISMATCH",
    "ROUTE_PROFILE_SCHEMA_INVALID",
    "RouteProfile",
    "ResolvedRouteProfileResource",
    "RouteProfileResourceError",
    "parse_route_profile_resource",
    "resolve_route_profile_resource",
    "validate_project_route_profile_resources",
    "evaluate_route_profile",
    "DEFAULT_ROUTE_PROFILE",
]
