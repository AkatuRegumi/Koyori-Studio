from __future__ import annotations

"""Planning-safe semantic projection for learned capability manifests.

SC1 deliberately keeps the sealed LC1 manifest bytes and content hashes immutable.
This module derives a typed, deterministic semantic view from an already-loaded
``LearnedCapabilityManifest``.  The projection is knowledge only: it cannot load a
Blueprint, compile a RuntimePlan, schedule capabilities, invoke a Runner, or grant
input/capture/controller authority.

Current promoted manifests already describe one verified SceneState transition plus
context preconditions.  SC1 normalizes that shape and also recognizes an explicit
``scene_state_predicate`` precondition for future legitimate manifest revisions.
Unknown/ambiguous legacy semantic shapes remain loadable through LC1, but the
projection marks them planning-ineligible instead of guessing their meaning.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import re
from typing import Any, Iterable, Mapping

from automation_studio.learned_capability_manifest import LearnedCapabilityManifest


LEARNED_CAPABILITY_SEMANTIC_PROJECTION_SCHEMA = "learned_capability_semantic_projection_v0_1"
LEARNED_CAPABILITY_SEMANTIC_PREDICATE_SCHEMA = "learned_capability_semantic_predicate_v0_1"
LEARNED_CAPABILITY_CONTEXT_CONSTRAINT_SCHEMA = "learned_capability_context_constraint_v0_1"
LEARNED_CAPABILITY_VERIFICATION_FACT_SCHEMA = "learned_capability_verification_fact_v0_1"
LEARNED_CAPABILITY_SEMANTIC_CONTRACT = (
    "derived_planning_safe_scene_state_predicate_effect_verification_context_projection_"
    "legacy_manifest_hash_immutable_fail_closed_no_planner_no_runtime_no_input_v0_1"
)

PLANNING_ADMISSION_STATES = frozenset({"promoted", "approved"})
CANONICAL_SCENE_TRANSITION_OPERATORS = frozenset(
    {"delta_gt", "delta_gte", "delta_lt", "delta_lte"}
)
CANONICAL_SCENE_OPERATORS = frozenset(
    {"eq", "ne", "gt", "gte", "lt", "lte", "truthy", "falsy", "within_radius_2d", *CANONICAL_SCENE_TRANSITION_OPERATORS}
)

_OPERATOR_ALIASES = {
    "==": "eq",
    "eq": "eq",
    "equals": "eq",
    "scene_path_equals": "eq",
    "!=": "ne",
    "ne": "ne",
    "not_equals": "ne",
    "scene_path_not_equals": "ne",
    ">": "gt",
    "gt": "gt",
    ">=": "gte",
    "gte": "gte",
    "<": "lt",
    "lt": "lt",
    "<=": "lte",
    "lte": "lte",
    "delta_gt": "delta_gt",
    "delta_gte": "delta_gte",
    "delta_lt": "delta_lt",
    "delta_lte": "delta_lte",
    "truthy": "truthy",
    "falsy": "falsy",
    "within_radius_2d": "within_radius_2d",
}

_PATH_SEGMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_SCALAR_TYPES = (str, int, float, bool, type(None))


class LearnedCapabilitySemanticContractError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise LearnedCapabilitySemanticContractError(f"{code}: {','.join(extra)}")


def _canonical_scene_path(value: Any) -> str:
    path = _stable_text(value)
    if not path or path.startswith(".") or path.endswith(".") or ".." in path:
        raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_PATH_INVALID")
    parts = path.split(".")
    if any(not _PATH_SEGMENT.fullmatch(part) for part in parts):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_PATH_INVALID")
    return ".".join(parts)


def _canonical_operator(value: Any) -> str:
    raw = _stable_text(value).lower()
    operator = _OPERATOR_ALIASES.get(raw, "")
    if operator not in CANONICAL_SCENE_OPERATORS:
        raise LearnedCapabilitySemanticContractError(
            f"SEMANTIC_SCENE_OPERATOR_UNSUPPORTED: {raw or '<empty>'}"
        )
    return operator


def euclidean_within_radius_2d(actual: Any, expected: Any) -> bool:
    """Return True iff 2D point ``actual`` lies within Euclidean circle ``expected``."""
    if not isinstance(actual, Mapping) or not isinstance(expected, Mapping):
        return False
    ax, ay = actual.get("x"), actual.get("y")
    ex, ey, radius = expected.get("x"), expected.get("y"), expected.get("radius")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (ax, ay, ex, ey, radius)):
        return False
    fax, fay, fex, fey, fr = float(ax), float(ay), float(ex), float(ey), float(radius)
    if not all(math.isfinite(v) for v in (fax, fay, fex, fey, fr)) or fr < 0.0:
        return False
    return math.hypot(fax - fex, fay - fey) <= fr


def _canonical_expected(operator: str, value: Any) -> Any:
    if operator in {"truthy", "falsy"}:
        return None
    if operator == "within_radius_2d":
        if not isinstance(value, Mapping):
            raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_CIRCLE_2D_REQUIRED")
        if set(value.keys()) != {"x", "y", "radius"}:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_CIRCLE_2D_FIELDS_INVALID")
        coords: dict[str, float] = {}
        for key in ("x", "y", "radius"):
            raw = value[key]
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_NUMERIC_REQUIRED")
            fval = float(raw)
            if not math.isfinite(fval):
                raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_NONFINITE")
            coords[key] = fval
        if coords["radius"] < 0.0:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_RADIUS_NEGATIVE")
        return coords
    if not isinstance(value, _SCALAR_TYPES):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_SCALAR_REQUIRED")
    if isinstance(value, float) and not math.isfinite(value):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_NONFINITE")
    if operator in {"gt", "gte", "lt", "lte", *CANONICAL_SCENE_TRANSITION_OPERATORS}:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_EXPECTED_NUMERIC_REQUIRED")
    return deepcopy(value)


def _bool_exact(value: Any, *, default: bool | None = None, code: str) -> bool:
    if value is None and default is not None:
        return bool(default)
    if not isinstance(value, bool):
        raise LearnedCapabilitySemanticContractError(code)
    return value


def _string_tuple(value: Any, *, code: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise LearnedCapabilitySemanticContractError(code)
    result = tuple(_stable_text(item) for item in value)
    if not result or any(not item for item in result):
        raise LearnedCapabilitySemanticContractError(code)
    return tuple(sorted(dict.fromkeys(result)))


@dataclass(frozen=True, slots=True)
class CanonicalSceneStatePredicate:
    scene_path: str
    operator: str
    expected: Any = None
    require_fresh: bool = True
    schema: str = LEARNED_CAPABILITY_SEMANTIC_PREDICATE_SCHEMA
    scope: str = "scene"

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_SEMANTIC_PREDICATE_SCHEMA:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_PREDICATE_SCHEMA_UNSUPPORTED")
        canonical_path = _canonical_scene_path(self.scene_path)
        canonical_operator = _canonical_operator(self.operator)
        canonical_expected = _canonical_expected(canonical_operator, self.expected)
        if not isinstance(self.require_fresh, bool):
            raise LearnedCapabilitySemanticContractError("SEMANTIC_PREDICATE_FRESHNESS_INVALID")
        if not isinstance(self.scope, str) or self.scope not in {"scene", "bound_target"}:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_PREDICATE_SCOPE_INVALID")
        object.__setattr__(self, "scene_path", canonical_path)
        object.__setattr__(self, "operator", canonical_operator)
        object.__setattr__(self, "expected", canonical_expected)

    @property
    def fact_key(self) -> str:
        return _sha256_payload(self.semantic_dict())

    def semantic_dict(self) -> dict[str, Any]:
        return {
            "subject": "scene_state",
            "scene_path": self.scene_path,
            "operator": self.operator,
            "expected": deepcopy(self.expected),
            # Omit the legacy default: old projection and manifest identities
            # must not change merely because the reader learned a new scope.
            **({"scope": self.scope} if self.scope != "scene" else {}),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            **self.semantic_dict(),
            "require_fresh": bool(self.require_fresh),
            "fact_key": self.fact_key,
        }


@dataclass(frozen=True, slots=True)
class CanonicalContextConstraint:
    context_kind: str
    key: str
    operator: str
    expected: Any
    schema: str = LEARNED_CAPABILITY_CONTEXT_CONSTRAINT_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_CONTEXT_CONSTRAINT_SCHEMA:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_CONTEXT_SCHEMA_UNSUPPORTED")
        if not _stable_text(self.context_kind) or not _stable_text(self.key):
            raise LearnedCapabilitySemanticContractError("SEMANTIC_CONTEXT_IDENTITY_EMPTY")
        if self.operator not in {"eq", "one_of"}:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_CONTEXT_OPERATOR_UNSUPPORTED")
        if self.operator == "eq":
            if not isinstance(self.expected, _SCALAR_TYPES) or self.expected in (None, ""):
                raise LearnedCapabilitySemanticContractError("SEMANTIC_CONTEXT_EXPECTED_INVALID")
            if isinstance(self.expected, float) and not math.isfinite(self.expected):
                raise LearnedCapabilitySemanticContractError("SEMANTIC_CONTEXT_EXPECTED_INVALID")
        else:
            values = _string_tuple(self.expected, code="SEMANTIC_CONTEXT_ONE_OF_INVALID")
            object.__setattr__(self, "expected", values)
        object.__setattr__(self, "context_kind", _stable_text(self.context_kind))
        object.__setattr__(self, "key", _stable_text(self.key))

    @property
    def constraint_key(self) -> str:
        expected: Any = list(self.expected) if isinstance(self.expected, tuple) else deepcopy(self.expected)
        return _sha256_payload(
            {
                "context_kind": self.context_kind,
                "key": self.key,
                "operator": self.operator,
                "expected": expected,
            }
        )

    def to_dict(self) -> dict[str, Any]:
        expected: Any = list(self.expected) if isinstance(self.expected, tuple) else deepcopy(self.expected)
        return {
            "schema": self.schema,
            "context_kind": self.context_kind,
            "key": self.key,
            "operator": self.operator,
            "expected": expected,
            "constraint_key": self.constraint_key,
        }


@dataclass(frozen=True, slots=True)
class CanonicalVerificationFact:
    predicate: CanonicalSceneStatePredicate
    settle_seconds: float = 0.0
    schema: str = LEARNED_CAPABILITY_VERIFICATION_FACT_SCHEMA
    verification_policy: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_VERIFICATION_FACT_SCHEMA:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_SCHEMA_UNSUPPORTED")
        if isinstance(self.settle_seconds, bool) or not isinstance(self.settle_seconds, (int, float)):
            raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_SETTLE_INVALID")
        settle = float(self.settle_seconds)
        if not math.isfinite(settle) or settle < 0.0 or settle > 10.0:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_SETTLE_INVALID")
        object.__setattr__(self, "settle_seconds", settle)
        if self.verification_policy:
            object.__setattr__(self, "verification_policy", normalize_effect_verification_policy(self.verification_policy))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "predicate": self.predicate.to_dict(),
            "settle_seconds": self.settle_seconds,
            **({"verification_policy": deepcopy(dict(self.verification_policy))} if self.verification_policy else {}),
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilitySemanticProjection:
    capability_id: str
    revision: str
    content_hash: str
    required_state_predicates: tuple[CanonicalSceneStatePredicate, ...] = ()
    provided_effects: tuple[CanonicalSceneStatePredicate, ...] = ()
    verification_facts: tuple[CanonicalVerificationFact, ...] = ()
    context_constraints: tuple[CanonicalContextConstraint, ...] = ()
    planning_eligible: bool = False
    ineligibility_reasons: tuple[str, ...] = ()
    source_manifest_schema: str = ""
    source_manifest_contract: str = ""
    schema: str = LEARNED_CAPABILITY_SEMANTIC_PROJECTION_SCHEMA
    contract: str = LEARNED_CAPABILITY_SEMANTIC_CONTRACT
    cleanup_effects: tuple[CanonicalSceneStatePredicate, ...] = field(default_factory=tuple)

    @property
    def semantic_projection_hash(self) -> str:
        return _sha256_payload(self.semantic_payload())

    def semantic_payload(self) -> dict[str, Any]:
        return {
            "required_state_predicates": [item.to_dict() for item in self.required_state_predicates],
            "provided_effects": [item.to_dict() for item in self.provided_effects],
            "verification_facts": [item.to_dict() for item in self.verification_facts],
            "context_constraints": [item.to_dict() for item in self.context_constraints],
            "cleanup_effects": [item.to_dict() for item in self.cleanup_effects],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            "source_manifest_schema": self.source_manifest_schema,
            "source_manifest_contract": self.source_manifest_contract,
            **self.semantic_payload(),
            "planning_eligible": bool(self.planning_eligible),
            "ineligibility_reasons": list(self.ineligibility_reasons),
            "semantic_projection_hash": self.semantic_projection_hash,
            "manifest_rewritten": False,
            "content_hash_changed": False,
            "blueprint_body_parsed": False,
            "planner_authority": False,
            "runtime_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "controller_authority": False,
            "registry_mutation_authority": False,
        }


def normalize_scene_state_predicate(
    payload: Mapping[str, Any],
    *,
    kind_required: bool = False,
    require_fresh_default: bool = True,
) -> CanonicalSceneStatePredicate:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_PREDICATE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {"scene_path", "operator", "expected", "require_fresh", "scope"}
    if kind_required:
        allowed.add("kind")
        if _stable_text(data.get("kind")) != "scene_state_predicate":
            raise LearnedCapabilitySemanticContractError("SEMANTIC_SCENE_PREDICATE_KIND_UNSUPPORTED")
    _strict_keys(data, allowed, "SEMANTIC_SCENE_PREDICATE_ADDITIONAL_FIELD")
    require_fresh = _bool_exact(
        data.get("require_fresh"),
        default=require_fresh_default,
        code="SEMANTIC_SCENE_PREDICATE_FRESHNESS_INVALID",
    )
    return CanonicalSceneStatePredicate(
        scene_path=_canonical_scene_path(data.get("scene_path")),
        operator=_canonical_operator(data.get("operator")),
        expected=deepcopy(data.get("expected")),
        require_fresh=require_fresh,
        scope=data.get("scope", "scene"),
    )


def normalize_verified_scene_state_effect(payload: Mapping[str, Any]) -> CanonicalSceneStatePredicate:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_EFFECT_OBJECT_REQUIRED")
    data = dict(payload)
    _strict_keys(
        data,
        {"kind", "scene_path", "operator", "expected", "scope"},
        "SEMANTIC_EFFECT_ADDITIONAL_FIELD",
    )
    if _stable_text(data.get("kind")) != "verified_scene_state_transition":
        raise LearnedCapabilitySemanticContractError("SEMANTIC_EFFECT_KIND_UNSUPPORTED")
    return CanonicalSceneStatePredicate(
        scene_path=_canonical_scene_path(data.get("scene_path")),
        operator=_canonical_operator(data.get("operator")),
        expected=deepcopy(data.get("expected")),
        require_fresh=True,
        scope=data.get("scope", "scene"),
    )


def normalize_scene_state_verification(payload: Mapping[str, Any]) -> CanonicalVerificationFact:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_OBJECT_REQUIRED")
    data = dict(payload)
    _strict_keys(
        data,
        {"scene_path", "operator", "expected", "require_fresh", "settle_seconds", "verification_policy", "scope"},
        "SEMANTIC_VERIFICATION_ADDITIONAL_FIELD",
    )
    predicate = normalize_scene_state_predicate(
        {
            "scene_path": data.get("scene_path"),
            "operator": data.get("operator"),
            "expected": deepcopy(data.get("expected")),
            "require_fresh": data.get("require_fresh", True),
            "scope": data.get("scope", "scene"),
        },
        require_fresh_default=True,
    )
    settle = data.get("settle_seconds", 0.0)
    policy = data.get("verification_policy", {})
    if not isinstance(policy, Mapping):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_POLICY_OBJECT_REQUIRED")
    return CanonicalVerificationFact(predicate=predicate, settle_seconds=settle, verification_policy=policy)


def normalize_effect_verification_policy(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Bounded evidence policy; alternatives do not add promised planning effects."""
    if not isinstance(payload, Mapping):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_POLICY_OBJECT_REQUIRED")
    data = dict(payload)
    _strict_keys(data, {"verification_window_ms", "sample_interval_ms", "min_usable_samples",
                        "min_confirmations", "numeric_deadband", "preconditions",
                        "availability", "alternatives"}, "SEMANTIC_VERIFICATION_POLICY_ADDITIONAL_FIELD")
    result: dict[str, Any] = {}
    for key, default, low, high in (
        ("verification_window_ms", 3000, 100, 30000),
        ("sample_interval_ms", 200, 20, 5000),
        ("min_usable_samples", 2, 2, 64),
        ("min_confirmations", 2, 2, 64),
    ):
        value = data.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise LearnedCapabilitySemanticContractError(f"SEMANTIC_VERIFICATION_POLICY_RANGE:{key}")
        result[key] = value
    capacity = min(64, 1 + (result["verification_window_ms"] - 1) // result["sample_interval_ms"])
    if not result["min_confirmations"] <= result["min_usable_samples"] <= capacity:
        raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_POLICY_SAMPLE_BUDGET")
    deadband = data.get("numeric_deadband", 0.0)
    if isinstance(deadband, bool) or not isinstance(deadband, (int, float)) or not math.isfinite(deadband) or not 0 <= deadband <= 1e12:
        raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_DEADBAND_INVALID")
    result["numeric_deadband"] = float(deadband)
    for key in ("preconditions", "availability", "alternatives"):
        raw = data.get(key, [])
        if not isinstance(raw, (list, tuple)) or len(raw) > 4:
            raise LearnedCapabilitySemanticContractError(f"SEMANTIC_VERIFICATION_PREDICATE_LIST:{key}")
        items = []
        for value in raw:
            if not isinstance(value, Mapping):
                raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_PREDICATE_OBJECT")
            leaf = dict(value)
            before_expected = leaf.pop("before_expected", None)
            predicate = normalize_scene_state_predicate(leaf)
            if predicate.scope != "scene" or predicate.require_fresh is not True or predicate.operator in CANONICAL_SCENE_TRANSITION_OPERATORS:
                raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_PREDICATE_INVALID")
            item = {k: v for k, v in predicate.to_dict().items() if k in {"scene_path", "operator", "expected", "require_fresh"}}
            if key == "alternatives":
                if predicate.operator != "eq" or not isinstance(predicate.expected, bool) or before_expected is not (not predicate.expected):
                    raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_ALTERNATIVE_TRANSITION_REQUIRED")
                item["before_expected"] = before_expected
            elif before_expected is not None:
                raise LearnedCapabilitySemanticContractError("SEMANTIC_VERIFICATION_BEFORE_EXPECTED_UNSUPPORTED")
            items.append(item)
        result[key] = items
    return result


def _precondition_projection(
    payloads: Iterable[Mapping[str, Any]],
) -> tuple[tuple[CanonicalSceneStatePredicate, ...], tuple[CanonicalContextConstraint, ...]]:
    state_predicates: list[CanonicalSceneStatePredicate] = []
    context_constraints: list[CanonicalContextConstraint] = []
    for raw in payloads:
        if not isinstance(raw, Mapping):
            raise LearnedCapabilitySemanticContractError("SEMANTIC_PRECONDITION_OBJECT_REQUIRED")
        data = dict(raw)
        kind = _stable_text(data.get("kind"))
        if kind == "scene_state_predicate":
            predicate = normalize_scene_state_predicate(data, kind_required=True)
            if predicate.operator in CANONICAL_SCENE_TRANSITION_OPERATORS:
                raise LearnedCapabilitySemanticContractError(
                    "SEMANTIC_PRECONDITION_TRANSITION_OPERATOR_UNSUPPORTED"
                )
            state_predicates.append(predicate)
            continue
        if kind == "environment_contract":
            _strict_keys(data, {"kind", "contract_id"}, "SEMANTIC_ENVIRONMENT_PRECONDITION_ADDITIONAL_FIELD")
            context_constraints.append(
                CanonicalContextConstraint(
                    "environment",
                    "environment_contract_id",
                    "eq",
                    _stable_text(data.get("contract_id")),
                )
            )
            continue
        if kind == "side_effect_policy":
            _strict_keys(data, {"kind", "one_of"}, "SEMANTIC_SIDE_EFFECT_PRECONDITION_ADDITIONAL_FIELD")
            context_constraints.append(
                CanonicalContextConstraint(
                    "authority",
                    "side_effect_policy",
                    "one_of",
                    _string_tuple(data.get("one_of"), code="SEMANTIC_SIDE_EFFECT_PRECONDITION_INVALID"),
                )
            )
            continue
        raise LearnedCapabilitySemanticContractError(
            f"SEMANTIC_PRECONDITION_KIND_UNSUPPORTED: {kind or '<empty>'}"
        )
    return tuple(state_predicates), tuple(context_constraints)


def _applicability_projection(payload: Mapping[str, Any]) -> tuple[CanonicalContextConstraint, ...]:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_APPLICABILITY_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "learning_scope_id",
        "environment_contract_id",
        "composition_family",
        "allowed_goal_intents",
        "allowed_side_effect_policies",
        "action_affordance",
        "execution_scope",
        "monitor_index",
    }
    _strict_keys(data, allowed, "SEMANTIC_APPLICABILITY_ADDITIONAL_FIELD")
    result: list[CanonicalContextConstraint] = []
    if "execution_scope" in data:
        scope = data["execution_scope"]
        if scope not in ("DISPLAY", "DESKTOP"):
            raise LearnedCapabilitySemanticContractError("SEMANTIC_DESKTOP_EXECUTION_SCOPE_INVALID")
        result.append(CanonicalContextConstraint("environment", "execution_scope", "eq", scope))
    if "monitor_index" in data:
        monitor = data["monitor_index"]
        if type(monitor) is not int or monitor < 0:
            raise LearnedCapabilitySemanticContractError("SEMANTIC_DESKTOP_MONITOR_INDEX_INVALID")
        result.append(CanonicalContextConstraint("environment", "monitor_index", "eq", monitor))
    for key, context_kind in (
        ("learning_scope_id", "learning_scope"),
        ("environment_contract_id", "environment"),
        ("composition_family", "composition"),
    ):
        value = _stable_text(data.get(key))
        if value:
            result.append(CanonicalContextConstraint(context_kind, key, "eq", value))
    if "allowed_goal_intents" in data:
        result.append(
            CanonicalContextConstraint(
                "goal",
                "goal_intent",
                "one_of",
                _string_tuple(data.get("allowed_goal_intents"), code="SEMANTIC_APPLICABILITY_GOAL_INTENTS_INVALID"),
            )
        )
    if "allowed_side_effect_policies" in data:
        result.append(
            CanonicalContextConstraint(
                "authority",
                "side_effect_policy",
                "one_of",
                _string_tuple(
                    data.get("allowed_side_effect_policies"),
                    code="SEMANTIC_APPLICABILITY_SIDE_EFFECTS_INVALID",
                ),
            )
        )
    if "action_affordance" in data and not isinstance(data.get("action_affordance"), Mapping):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_APPLICABILITY_ACTION_AFFORDANCE_INVALID")
    return tuple(result)


def _dedupe_context_constraints(
    constraints: Iterable[CanonicalContextConstraint],
) -> tuple[CanonicalContextConstraint, ...]:
    by_key: dict[str, CanonicalContextConstraint] = {}
    for constraint in constraints:
        by_key[constraint.constraint_key] = constraint
    return tuple(by_key[key] for key in sorted(by_key))


def _consistency_reasons(
    manifest: LearnedCapabilityManifest,
    *,
    required_state_predicates: tuple[CanonicalSceneStatePredicate, ...],
    effect: CanonicalSceneStatePredicate | None,
    verification: CanonicalVerificationFact | None,
    context_constraints: tuple[CanonicalContextConstraint, ...],
) -> list[str]:
    reasons: list[str] = []
    if manifest.admission_state not in PLANNING_ADMISSION_STATES:
        reasons.append(f"admission_state_not_planning_admitted:{manifest.admission_state}")
    if effect is None:
        reasons.append("provided_effect_missing")
    if verification is None:
        reasons.append("verification_fact_missing")
    if verification is not None and verification.verification_policy.get("alternatives"):
        reasons.append("verification_alternative_does_not_prove_primary_effect")
    if effect is not None and verification is not None:
        if effect.fact_key != verification.predicate.fact_key:
            reasons.append("effect_verification_fact_mismatch")
        if verification.predicate.require_fresh is not True:
            reasons.append("verification_not_fresh")
    scoped_predicates = (*required_state_predicates, effect) if effect else required_state_predicates
    if any(item.scope == "bound_target" for item in scoped_predicates):
        # The scene-only composition planner owns no selected instance. The
        # target-bound consumer must supply and validate that context explicitly.
        reasons.append("bound_target_context_required")
    if any(item.require_fresh is not True for item in required_state_predicates):
        reasons.append("required_state_predicate_not_fresh")

    environment_values = {
        str(item.expected)
        for item in context_constraints
        if item.key == "environment_contract_id" and item.operator == "eq"
    }
    intent_environment = _stable_text(manifest.intent_signature.get("environment_contract_id"))
    if intent_environment:
        environment_values.add(intent_environment)
    if len(environment_values) > 1:
        reasons.append("environment_contract_context_mismatch")

    allowed_side_effect_sets = [
        set(item.expected)
        for item in context_constraints
        if item.key == "side_effect_policy" and item.operator == "one_of" and isinstance(item.expected, tuple)
    ]
    if any(manifest.side_effect_policy not in values for values in allowed_side_effect_sets):
        reasons.append("side_effect_policy_outside_declared_context")
    return reasons


def project_learned_capability_semantics(
    manifest: LearnedCapabilityManifest,
) -> LearnedCapabilitySemanticProjection:
    if not isinstance(manifest, LearnedCapabilityManifest):
        raise LearnedCapabilitySemanticContractError("SEMANTIC_MANIFEST_OBJECT_REQUIRED")

    reasons: list[str] = []
    required_state_predicates: tuple[CanonicalSceneStatePredicate, ...] = ()
    precondition_context: tuple[CanonicalContextConstraint, ...] = ()
    applicability_context: tuple[CanonicalContextConstraint, ...] = ()
    effect: CanonicalSceneStatePredicate | None = None
    verification: CanonicalVerificationFact | None = None

    try:
        required_state_predicates, precondition_context = _precondition_projection(manifest.preconditions)
    except LearnedCapabilitySemanticContractError as exc:
        reasons.append(f"preconditions_unusable:{exc}")
    try:
        effect = normalize_verified_scene_state_effect(manifest.effect_signature)
    except LearnedCapabilitySemanticContractError as exc:
        reasons.append(f"effect_unusable:{exc}")
    try:
        verification = normalize_scene_state_verification(manifest.verification)
    except LearnedCapabilitySemanticContractError as exc:
        reasons.append(f"verification_unusable:{exc}")
    try:
        applicability_context = _applicability_projection(manifest.applicability)
    except LearnedCapabilitySemanticContractError as exc:
        reasons.append(f"applicability_unusable:{exc}")

    context_constraints = _dedupe_context_constraints((*precondition_context, *applicability_context))
    reasons.extend(
        _consistency_reasons(
            manifest,
            required_state_predicates=required_state_predicates,
            effect=effect,
            verification=verification,
            context_constraints=context_constraints,
        )
    )
    stable_reasons = tuple(sorted(dict.fromkeys(reasons)))
    return LearnedCapabilitySemanticProjection(
        capability_id=manifest.capability_id,
        revision=manifest.revision,
        content_hash=manifest.content_hash,
        required_state_predicates=required_state_predicates,
        provided_effects=((effect,) if effect is not None else ()),
        verification_facts=((verification,) if verification is not None else ()),
        context_constraints=context_constraints,
        cleanup_effects=(),
        planning_eligible=not stable_reasons,
        ineligibility_reasons=stable_reasons,
        source_manifest_schema=manifest.schema,
        source_manifest_contract=manifest.contract,
    )


__all__ = [
    "CANONICAL_SCENE_OPERATORS",
    "CANONICAL_SCENE_TRANSITION_OPERATORS",
    "LEARNED_CAPABILITY_CONTEXT_CONSTRAINT_SCHEMA",
    "LEARNED_CAPABILITY_SEMANTIC_CONTRACT",
    "LEARNED_CAPABILITY_SEMANTIC_PREDICATE_SCHEMA",
    "LEARNED_CAPABILITY_SEMANTIC_PROJECTION_SCHEMA",
    "LEARNED_CAPABILITY_VERIFICATION_FACT_SCHEMA",
    "PLANNING_ADMISSION_STATES",
    "CanonicalContextConstraint",
    "CanonicalSceneStatePredicate",
    "CanonicalVerificationFact",
    "LearnedCapabilitySemanticContractError",
    "LearnedCapabilitySemanticProjection",
    "euclidean_within_radius_2d",
    "normalize_scene_state_predicate",
    "normalize_scene_state_verification",
    "normalize_verified_scene_state_effect",
    "project_learned_capability_semantics",
]
