from __future__ import annotations

"""Saved BehaviorProfile resource for Layer 6 M-plan integration.

BehaviorProfile is an authoring-side declarative policy resource. It converts
fresh SceneState facts into semantic ``BehaviorIntentCandidate`` records through
the existing ``declarative_candidate_evaluator`` runtime op. It deliberately
contains no executor, controller, input-backend, capture, model-approval, Qt, or
Runner authority.
"""

import math
from dataclasses import dataclass
from copy import deepcopy
from typing import Any, Mapping, TYPE_CHECKING

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource


BEHAVIOR_PROFILE_RESOURCE_TYPE = "behavior_profile"
BEHAVIOR_PROFILE_SCHEMA = "behavior_profile_v0_1"
BEHAVIOR_PROFILE_CONTRACT = (
    "saved_behavior_profile_scene_state_to_semantic_intent_candidates_via_existing_"
    "declarative_candidate_evaluator_no_executor_no_controller_no_input_no_capture_"
    "no_model_approval_no_second_runner_v0_1"
)

BEHAVIOR_PROFILE_NOT_FOUND = "BEHAVIOR_PROFILE_NOT_FOUND"
BEHAVIOR_PROFILE_TYPE_MISMATCH = "BEHAVIOR_PROFILE_TYPE_MISMATCH"
BEHAVIOR_PROFILE_SCHEMA_INVALID = "BEHAVIOR_PROFILE_SCHEMA_INVALID"

_FORBIDDEN_AUTHORITY_KEYS = frozenset({
    "executor_ref",
    "executor_id",
    "executor_kind",
    "task_type",
    "controller_ref",
    "controller_id",
    "controller_kind",
    "input",
    "input_backend",
    "input_transport",
    "output_transport",
    "capture",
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

_ALLOWED_RULE_KEYS = frozenset({
    "rule_id",
    "enabled",
    "conditions",
    "all",
    "any",
    "none",
    "for_each",
    "for_each_entity",
    "candidate",
    "parameter_search",
})

_SEMANTIC_VERIFICATION_OPERATORS = frozenset({
    "eq",
    "ne",
    "changed",
    "gt",
    "gte",
    "lt",
    "lte",
    "gt_before",
    "lt_before",
})
_SEMANTIC_VERIFICATION_SCOPES = frozenset({"scene", "bound_target"})
_UTILITY_SCORING_TRANSFORMS = frozenset({"linear", "tanh", "clamp"})
_UTILITY_SCORING_MISSING_POLICIES = frozenset({"skip", "zero", "reject_candidate"})
_EFFECT_ASSERTION_KINDS = frozenset({
    "observation_matched",
    "scene_path_equals",
    "scene_path_not_equals",
    "scene_path_increased",
    "scene_path_decreased",
    "scene_path_changed",
})
_EFFECT_ASSERTION_ALLOWED_KEYS = frozenset({
    "kind",
    "scene_path",
    "expected",
    "negative_on_fresh_mismatch",
    "max_age_ms",
    "require_input_issued",
})
_UTILITY_TERM_ALLOWED_KEYS = frozenset({
    "term_id",
    "path",
    "weight",
    "baseline",
    "scale",
    "transform",
    "clamp_min",
    "clamp_max",
    "missing_policy",
    "when_missing_contribution",
    "weight_min",
    "weight_max",
})


def _finite_number(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{field_name} must be a finite number")
    return float(value)


def _validate_utility_scoring(candidate: Mapping[str, Any], *, rule_id: str) -> None:
    raw_scoring = candidate.get("utility_scoring")
    if raw_scoring in (None, [], {}):
        return
    if isinstance(raw_scoring, list):
        terms = raw_scoring
    elif isinstance(raw_scoring, Mapping):
        allowed = {"terms", "min_utility", "max_utility", "abstain_below", "portfolio_feature_namespace"}
        unknown = set(raw_scoring) - allowed
        if unknown:
            raise ValueError(
                f"BehaviorProfile rule {rule_id!r} candidate.utility_scoring contains unsupported fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        min_u = raw_scoring.get("min_utility")
        max_u = raw_scoring.get("max_utility")
        abstain_below = raw_scoring.get("abstain_below")
        if min_u is not None:
            _finite_number(min_u, field_name=f"rule {rule_id!r} utility_scoring.min_utility")
        if max_u is not None:
            _finite_number(max_u, field_name=f"rule {rule_id!r} utility_scoring.max_utility")
        if abstain_below is not None:
            _finite_number(abstain_below, field_name=f"rule {rule_id!r} utility_scoring.abstain_below")
        if min_u is not None and max_u is not None and float(min_u) > float(max_u):
            raise ValueError(f"BehaviorProfile rule {rule_id!r} utility_scoring min_utility > max_utility")
        terms = raw_scoring.get("terms", [])
    else:
        raise TypeError(f"BehaviorProfile rule {rule_id!r} candidate.utility_scoring must be a list or object")
    if not isinstance(terms, list):
        raise TypeError(f"BehaviorProfile rule {rule_id!r} utility_scoring.terms must be a list")
    for idx, raw_term in enumerate(terms):
        if not isinstance(raw_term, Mapping):
            raise TypeError(f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}] must be an object")
        unknown_term = set(raw_term) - _UTILITY_TERM_ALLOWED_KEYS
        if unknown_term:
            raise ValueError(
                f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}] contains unsupported fields: "
                + ", ".join(sorted(str(item) for item in unknown_term))
            )
        path = str(raw_term.get("path", "") or "").strip()
        if not path:
            raise ValueError(f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}].path is required")
        weight = _finite_number(raw_term.get("weight", 0.0), field_name=f"utility_scoring[{idx}].weight")
        if "baseline" in raw_term and raw_term["baseline"] is not None:
            _finite_number(raw_term["baseline"], field_name=f"utility_scoring[{idx}].baseline")
        if "scale" in raw_term and raw_term["scale"] is not None:
            scale = _finite_number(raw_term["scale"], field_name=f"utility_scoring[{idx}].scale")
            if scale <= 0.0:
                raise ValueError(f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}].scale must be > 0")
        transform = str(raw_term.get("transform", "linear") or "linear").strip().lower()
        if transform not in _UTILITY_SCORING_TRANSFORMS:
            raise ValueError(f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}].transform {transform!r} is unsupported")
        missing_policy = str(raw_term.get("missing_policy", "skip") or "skip").strip().lower()
        if missing_policy not in _UTILITY_SCORING_MISSING_POLICIES:
            raise ValueError(
                f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}].missing_policy {missing_policy!r} is unsupported"
            )
        if "when_missing_contribution" in raw_term and raw_term["when_missing_contribution"] is not None:
            _finite_number(
                raw_term["when_missing_contribution"],
                field_name=f"utility_scoring[{idx}].when_missing_contribution",
            )
        cmin = raw_term.get("clamp_min")
        cmax = raw_term.get("clamp_max")
        if cmin is not None:
            _finite_number(cmin, field_name=f"utility_scoring[{idx}].clamp_min")
        if cmax is not None:
            _finite_number(cmax, field_name=f"utility_scoring[{idx}].clamp_max")
        if cmin is not None and cmax is not None and float(cmin) > float(cmax):
            raise ValueError(f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}] clamp_min > clamp_max")
        wmin = _finite_number(raw_term.get("weight_min", -1000.0), field_name=f"utility_scoring[{idx}].weight_min")
        wmax = _finite_number(raw_term.get("weight_max", 1000.0), field_name=f"utility_scoring[{idx}].weight_max")
        if wmin > wmax:
            raise ValueError(f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}] weight_min > weight_max")
        if not (wmin <= weight <= wmax):
            raise ValueError(f"BehaviorProfile rule {rule_id!r} utility_scoring[{idx}].weight outside [weight_min, weight_max]")


def _validate_single_effect_assertion(raw: Any, *, field_label: str, rule_id: str) -> None:
    if raw in (None, {}):
        return
    if not isinstance(raw, Mapping):
        raise TypeError(f"BehaviorProfile rule {rule_id!r} {field_label} must be an object")
    unknown = set(raw) - _EFFECT_ASSERTION_ALLOWED_KEYS
    if unknown:
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} {field_label} contains unsupported fields: "
            + ", ".join(sorted(str(item) for item in unknown))
        )
    kind = str(raw.get("kind", "") or "").strip()
    if kind not in _EFFECT_ASSERTION_KINDS:
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} {field_label}.kind {kind!r} is unsupported"
        )
    if kind != "observation_matched":
        scene_path = str(raw.get("scene_path", "") or "").strip()
        if not scene_path:
            raise ValueError(
                f"BehaviorProfile rule {rule_id!r} {field_label}.scene_path is required"
            )
    if kind in {"observation_matched", "scene_path_equals", "scene_path_not_equals"} and "expected" not in raw:
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} {field_label}.expected is required for {kind!r}"
        )
    if "max_age_ms" in raw and raw["max_age_ms"] is not None:
        max_age = _finite_number(raw["max_age_ms"], field_name=f"rule {rule_id!r} {field_label}.max_age_ms")
        if max_age <= 0.0:
            raise ValueError(f"BehaviorProfile rule {rule_id!r} {field_label}.max_age_ms must be > 0")


def _validate_effect_assertion(candidate: Mapping[str, Any], *, rule_id: str) -> None:
    _validate_single_effect_assertion(
        candidate.get("effect_assertion"),
        field_label="candidate.effect_assertion",
        rule_id=rule_id,
    )
    payload = candidate.get("payload")
    if isinstance(payload, Mapping) and "effect_assertion" in payload:
        _validate_single_effect_assertion(
            payload.get("effect_assertion"),
            field_label="candidate.payload.effect_assertion",
            rule_id=rule_id,
        )


def _assert_no_authority_fields(value: Any, *, path: str = "") -> None:
    if isinstance(value, Mapping):
        for raw_key, item in value.items():
            key = str(raw_key)
            child = f"{path}.{key}" if path else key
            if key in _FORBIDDEN_AUTHORITY_KEYS:
                raise ValueError(f"BehaviorProfile contains forbidden authority field {child!r}")
            _assert_no_authority_fields(item, path=child)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_authority_fields(item, path=f"{path}[{index}]")


def _validate_condition_list(value: Any, *, field_name: str, rule_id: str) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise TypeError(f"BehaviorProfile rule {rule_id!r} {field_name} must be a list")
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise TypeError(
                f"BehaviorProfile rule {rule_id!r} {field_name}[{index}] must be an object"
            )
        path = str(item.get("path", "") or "").strip()
        if not path:
            raise ValueError(
                f"BehaviorProfile rule {rule_id!r} {field_name}[{index}] path is required"
            )


def _validate_semantic_action_authoring(
    candidate: Mapping[str, Any],
    *,
    rule_id: str,
    target_expanding: bool,
) -> None:
    payload_raw = candidate.get("payload", {})
    if payload_raw in (None, ""):
        payload_raw = {}
    if not isinstance(payload_raw, Mapping):
        raise TypeError(f"BehaviorProfile rule {rule_id!r} candidate.payload must be an object")
    payload = dict(payload_raw)
    if "semantic_action" not in payload:
        return

    semantic_action = payload.get("semantic_action")
    if not isinstance(semantic_action, str) or not semantic_action.strip():
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} candidate.payload.semantic_action must be a non-empty string"
        )
    verification = payload.get("verification")
    if not isinstance(verification, Mapping):
        raise TypeError(
            f"BehaviorProfile rule {rule_id!r} semantic_action requires candidate.payload.verification object"
        )
    path = str(verification.get("path", "") or "").strip()
    if not path:
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} candidate.payload.verification.path is required"
        )
    operator = str(verification.get("operator", "eq") or "eq").strip().lower()
    if operator not in _SEMANTIC_VERIFICATION_OPERATORS:
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} candidate.payload.verification.operator "
            f"{operator!r} is unsupported"
        )
    scope = str(verification.get("scope", "scene") or "scene").strip().lower()
    if scope not in _SEMANTIC_VERIFICATION_SCOPES:
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} candidate.payload.verification.scope "
            f"{scope!r} is unsupported"
        )
    if target_expanding and scope != "bound_target":
        raise ValueError(
            f"BehaviorProfile rule {rule_id!r} target-expanded semantic_action requires "
            "candidate.payload.verification.scope='bound_target'"
        )


def _validate_rule(raw: Mapping[str, Any], *, index: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"BehaviorProfile candidate_rules[{index}] must be an object")
    rule = deepcopy(dict(raw))
    unknown = set(rule) - _ALLOWED_RULE_KEYS
    if unknown:
        raise ValueError(
            f"BehaviorProfile candidate_rules[{index}] contains unsupported fields: "
            + ", ".join(sorted(str(item) for item in unknown))
        )
    rule_id = str(rule.get("rule_id", "") or "").strip()
    if not rule_id:
        raise ValueError(f"BehaviorProfile candidate_rules[{index}].rule_id is required")
    for field_name in ("conditions", "all", "any", "none"):
        if field_name in rule:
            _validate_condition_list(rule.get(field_name), field_name=field_name, rule_id=rule_id)
    for_each = rule.get("for_each", rule.get("for_each_entity"))
    if for_each not in (None, "", {}, True) and not isinstance(for_each, (str, Mapping)):
        raise TypeError(f"BehaviorProfile rule {rule_id!r} for_each must be a string/object/true")
    if isinstance(for_each, Mapping):
        where = for_each.get("where", [])
        if where:
            _validate_condition_list(where, field_name="for_each.where", rule_id=rule_id)
    candidate = rule.get("candidate")
    if not isinstance(candidate, Mapping):
        raise TypeError(f"BehaviorProfile rule {rule_id!r} candidate must be an object")
    intent_kind = candidate.get("intent_kind")
    if not isinstance(intent_kind, str) or not intent_kind.strip():
        raise ValueError(f"BehaviorProfile rule {rule_id!r} candidate.intent_kind is required")
    target_expanding = for_each not in (None, "", {})
    _validate_semantic_action_authoring(
        candidate,
        rule_id=rule_id,
        target_expanding=target_expanding,
    )
    _validate_utility_scoring(candidate, rule_id=rule_id)
    _validate_effect_assertion(candidate, rule_id=rule_id)
    _assert_no_authority_fields(rule, path=f"candidate_rules[{index}]")
    if "parameter_search" in rule:
        from automation_studio.strategy_decision_projection import (
            bounded_parameter_variants, normalize_strategy_decision_context,
        )

        context = normalize_strategy_decision_context(candidate.get("strategy_decision_context"))
        if context.approved_strategy_ids != (context.strategy_id,) or target_expanding:
            raise ValueError("G3_PARAMETER_SEARCH_REQUIRES_ONE_AUTHORED_BASELINE")
        bounded_parameter_variants(rule["parameter_search"], candidate.get("payload", {}), context.to_dict())
    return rule


@dataclass(frozen=True, slots=True)
class BehaviorProfile:
    profile_id: str
    candidate_rules: tuple[dict[str, Any], ...]
    display_name: str = ""
    scope: dict[str, Any] | None = None
    default_candidate_ttl_ms: int = 800
    schema_version: str = BEHAVIOR_PROFILE_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "BehaviorProfile":
        if not isinstance(value, Mapping):
            raise TypeError("behavior_profile must be an object")
        allowed = {
            "schema_version",
            "profile_id",
            "display_name",
            "scope",
            "default_candidate_ttl_ms",
            "candidate_rules",
        }
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(
                "behavior_profile contains unsupported fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        schema = str(value.get("schema_version", BEHAVIOR_PROFILE_SCHEMA) or BEHAVIOR_PROFILE_SCHEMA)
        if schema != BEHAVIOR_PROFILE_SCHEMA:
            raise ValueError(f"behavior_profile.schema_version must equal {BEHAVIOR_PROFILE_SCHEMA!r}")
        profile_id = str(value.get("profile_id", "") or "").strip()
        if not profile_id:
            raise ValueError("behavior_profile.profile_id is required")
        display_name = str(value.get("display_name", "") or "")
        raw_scope = value.get("scope", {})
        if not isinstance(raw_scope, Mapping):
            raise TypeError("behavior_profile.scope must be an object")
        scope: dict[str, Any] = {}
        for raw_key, raw_value in raw_scope.items():
            key = str(raw_key or "").strip()
            if not key:
                raise ValueError("behavior_profile.scope keys must be non-empty")
            if isinstance(raw_value, (Mapping, list, tuple, set)):
                raise ValueError(f"behavior_profile.scope[{key!r}] must be scalar")
            scope[key] = raw_value
        ttl = int(value.get("default_candidate_ttl_ms", 800) or 800)
        if not 1 <= ttl <= 120000:
            raise ValueError("behavior_profile.default_candidate_ttl_ms must be between 1 and 120000")
        raw_rules = value.get("candidate_rules", [])
        if not isinstance(raw_rules, list) or not raw_rules:
            raise ValueError("behavior_profile.candidate_rules must be a non-empty list")
        rules = tuple(_validate_rule(dict(item), index=index) for index, item in enumerate(raw_rules))
        if len(rules) != 1 and any("parameter_search" in rule for rule in rules):
            raise ValueError("G3_PARAMETER_SEARCH_REQUIRES_ONE_AUTHORED_BASELINE")
        rule_ids = [str(item.get("rule_id", "")) for item in rules]
        if len(set(rule_ids)) != len(rule_ids):
            raise ValueError("behavior_profile candidate rule_id values must be unique")
        _assert_no_authority_fields(scope, path="scope")
        return cls(
            profile_id=profile_id,
            candidate_rules=rules,
            display_name=display_name,
            scope=scope,
            default_candidate_ttl_ms=ttl,
            schema_version=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "scope": dict(self.scope or {}),
            "default_candidate_ttl_ms": int(self.default_candidate_ttl_ms),
            "candidate_rules": [deepcopy(item) for item in self.candidate_rules],
        }


@dataclass(frozen=True, slots=True)
class ResolvedBehaviorProfileResource:
    resource_id: str
    profile_id: str
    value: dict[str, Any]


class BehaviorProfileResourceError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


def parse_behavior_profile_resource(resource: "BlueprintV2Resource") -> ResolvedBehaviorProfileResource:
    if str(resource.resource_type) != BEHAVIOR_PROFILE_RESOURCE_TYPE:
        raise BehaviorProfileResourceError(
            BEHAVIOR_PROFILE_TYPE_MISMATCH,
            f"resource {resource.id!r} must be {BEHAVIOR_PROFILE_RESOURCE_TYPE}",
        )
    if not isinstance(resource.value, Mapping):
        raise BehaviorProfileResourceError(
            BEHAVIOR_PROFILE_SCHEMA_INVALID,
            f"resource {resource.id!r} value must be an object",
        )
    try:
        profile = BehaviorProfile.from_dict(dict(resource.value))
    except (TypeError, ValueError) as exc:
        raise BehaviorProfileResourceError(
            BEHAVIOR_PROFILE_SCHEMA_INVALID,
            f"resource {resource.id!r}: {exc}",
        ) from exc
    return ResolvedBehaviorProfileResource(
        resource_id=str(resource.id),
        profile_id=profile.profile_id,
        value=profile.to_dict(),
    )


def _resource_index(project: "BlueprintV2Project") -> dict[str, "BlueprintV2Resource"]:
    result: dict[str, "BlueprintV2Resource"] = {}
    for resource in project.resources:
        result[str(resource.id)] = resource
        if str(resource.resource_type) != BEHAVIOR_PROFILE_RESOURCE_TYPE:
            continue
        if isinstance(resource.value, Mapping):
            profile_id = str(resource.value.get("profile_id", "") or "").strip()
            if profile_id:
                result.setdefault(profile_id, resource)
    return result


def resolve_behavior_profile_resource(
    project: "BlueprintV2Project",
    profile_ref: str,
) -> ResolvedBehaviorProfileResource:
    reference = str(profile_ref or "").strip()
    resource = _resource_index(project).get(reference)
    if resource is None:
        raise BehaviorProfileResourceError(
            BEHAVIOR_PROFILE_NOT_FOUND,
            f"behavior profile resource {reference!r} was not found",
        )
    if str(resource.resource_type) != BEHAVIOR_PROFILE_RESOURCE_TYPE:
        raise BehaviorProfileResourceError(
            BEHAVIOR_PROFILE_TYPE_MISMATCH,
            f"behavior profile resource {reference!r} must be {BEHAVIOR_PROFILE_RESOURCE_TYPE}, actual={resource.resource_type}",
        )
    return parse_behavior_profile_resource(resource)


def validate_project_behavior_profile_resources(project: "BlueprintV2Project") -> list[str]:
    errors: list[str] = []
    for resource in project.resources:
        if str(resource.resource_type) != BEHAVIOR_PROFILE_RESOURCE_TYPE:
            continue
        try:
            parse_behavior_profile_resource(resource)
        except BehaviorProfileResourceError as exc:
            errors.append(str(exc))
    for node in project.nodes:
        if str(node.spec) != "orchestrator.behavior_profile":
            continue
        profile_ref = str(dict(node.params or {}).get("behavior_profile_id", "") or "").strip()
        if profile_ref:
            try:
                resolve_behavior_profile_resource(project, profile_ref)
            except BehaviorProfileResourceError as exc:
                errors.append(f"node {node.id}: behavior_profile_id: {exc}")
    return errors


DEFAULT_BEHAVIOR_PROFILE = {
    "schema_version": BEHAVIOR_PROFILE_SCHEMA,
    "profile_id": "",
    "display_name": "",
    "scope": {},
    "default_candidate_ttl_ms": 800,
    "candidate_rules": [
        {
            "rule_id": "example_ready_candidate",
            "conditions": [{"path": "facts.ready", "operator": "truthy"}],
            "candidate": {
                "intent_kind": "semantic.example",
                "priority": 10,
                "utility": 0,
            },
        }
    ],
}


__all__ = [
    "BEHAVIOR_PROFILE_RESOURCE_TYPE",
    "BEHAVIOR_PROFILE_SCHEMA",
    "BEHAVIOR_PROFILE_CONTRACT",
    "BEHAVIOR_PROFILE_NOT_FOUND",
    "BEHAVIOR_PROFILE_TYPE_MISMATCH",
    "BEHAVIOR_PROFILE_SCHEMA_INVALID",
    "BehaviorProfile",
    "ResolvedBehaviorProfileResource",
    "BehaviorProfileResourceError",
    "parse_behavior_profile_resource",
    "resolve_behavior_profile_resource",
    "validate_project_behavior_profile_resources",
    "DEFAULT_BEHAVIOR_PROFILE",
]
