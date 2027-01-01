from __future__ import annotations

"""Canonical Phase 12 self-authoring behavior composition service.

This module is authoring-only.  It accepts one already-admitted typed
``EnvironmentGoalRequest`` plus one explicit normal Blueprint v2 environment
seed, discovers existing declared capabilities, produces a ``CompositionProposal``
and ``BlueprintDraftRecipe``, materializes/saves a normal Blueprint v2 document,
and stops.  It never creates a RuntimePlan execution route, Runner, input
permission, Provider, shell command, StrategyMemory write, or bottom-level
capability.

The first generic composition family is a bounded verified atomic side effect:

    existing action capability -> bounded settle -> fresh SceneState -> typed
    postcondition -> success / terminal failure

The action itself is discovered from NodeSpec metadata and parameter contracts;
there is no target-title, coordinate, benchmark or page-specific branch here.
Environment-specific capture/input resources and verification facts live in the
explicit host/user-authored seed Blueprint.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable

from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftAuthoringError,
    BlueprintDraftEdgeSpec,
    BlueprintDraftObjectSpec,
    BlueprintDraftRecipe,
    MaterializedBlueprintDraft,
    load_blueprint_draft_seed,
    materialize_blueprint_draft,
    save_materialized_blueprint_draft,
)
from automation_studio.capability_discovery import (
    SOURCE_NODE_SPEC,
    CapabilityCatalogSnapshot,
    CapabilityDescriptor,
    CapabilityDiscoveryResult,
    CapabilityGap,
    CapabilityMatch,
    CapabilityQuery,
    CapabilityRequirement,
    CompositionProposal,
    build_capability_catalog_snapshot,
    discover_capabilities,
    propose_composition,
)
from automation_studio.environment_goal_contract import (
    REQUEST_SIDE_EFFECT_CLASSES,
    canonicalize_environment_goal_request,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.param_validation import validate_param_value


SELF_AUTHORING_ENVIRONMENT_SCHEMA = "self_authoring_environment_contract_v0_1"
SELF_AUTHORING_RESULT_SCHEMA = "self_authoring_behavior_draft_result_v0_1"
SELF_AUTHORING_CONTRACT = (
    "admitted_typed_goal_plus_explicit_resource_only_environment_seed_to_readonly_capability_"
    "discovery_composition_proposal_normal_blueprintv2_draft_standard_validation_compile_save_"
    "verified_atomic_side_effect_scaffold_no_runtimeplan_no_runner_no_direct_input_no_shell_"
    "no_strategy_memory_write_no_new_bottom_level_capability_v0_1"
)

_GOAL_FIELD_BINDINGS = frozenset({"requested_state"})
_SUPPORTED_COMPOSITION_FAMILIES = frozenset({"verified_atomic_side_effect"})


class SelfAuthoringBehaviorError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code or "SELF_AUTHORING_BEHAVIOR_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}")


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _stable_tuple(values: Iterable[Any]) -> tuple[str, ...]:
    return tuple(sorted({_stable_text(item) for item in values if _stable_text(item)}))


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(prefix: str, payload: Any, length: int = 24) -> str:
    return f"{prefix}.{sha256(_canonical_json(payload).encode('utf-8')).hexdigest()[:length]}"


@dataclass(frozen=True, slots=True)
class SelfAuthoringVerificationContract:
    scene_path: str
    operator: str
    expected: Any
    require_fresh: bool = True
    settle_seconds: float = 0.25

    def __post_init__(self) -> None:
        if not _stable_text(self.scene_path):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_VERIFICATION_PATH_EMPTY", "verification scene_path is empty"
            )
        if self.operator not in {"==", "!=", ">", ">=", "<", "<=", "truthy", "falsy"}:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_VERIFICATION_OPERATOR_UNSUPPORTED",
                f"unsupported verification operator: {self.operator!r}",
            )
        if float(self.settle_seconds) < 0.0 or float(self.settle_seconds) > 10.0:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_SETTLE_SECONDS_INVALID", "settle_seconds must be in [0, 10]"
            )

    @classmethod
    def from_dict(cls, payload: Any) -> "SelfAuthoringVerificationContract":
        if not isinstance(payload, dict):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_VERIFICATION_CONTRACT_REQUIRED",
                "environment seed must declare a verification object",
            )
        allowed = {"scene_path", "operator", "expected", "require_fresh", "settle_seconds"}
        extra = sorted(set(payload) - allowed)
        if extra:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_VERIFICATION_ADDITIONAL_FIELD", ",".join(extra)
            )
        return cls(
            scene_path=_stable_text(payload.get("scene_path")),
            operator=_stable_text(payload.get("operator", ">=")) or ">=",
            expected=deepcopy(payload.get("expected")),
            require_fresh=bool(payload.get("require_fresh", True)),
            settle_seconds=float(payload.get("settle_seconds", 0.25) or 0.0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_path": self.scene_path,
            "operator": self.operator,
            "expected": deepcopy(self.expected),
            "require_fresh": bool(self.require_fresh),
            "settle_seconds": float(self.settle_seconds),
        }


@dataclass(frozen=True, slots=True)
class SelfAuthoringActionAffordance:
    required_tags: tuple[str, ...]
    goal_parameter_bindings: tuple[tuple[str, str], ...]
    literal_params: tuple[tuple[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if not self.required_tags:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ACTION_TAGS_EMPTY", "action affordance requires typed capability tags"
            )
        names = [name for name, _source in self.goal_parameter_bindings]
        names.extend(name for name, _value in self.literal_params)
        if len(names) != len(set(names)):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ACTION_PARAM_DUPLICATE", "action affordance parameter names must be unique"
            )
        for name, source in self.goal_parameter_bindings:
            if not _stable_text(name):
                raise SelfAuthoringBehaviorError(
                    "SELF_AUTHORING_ACTION_PARAM_NAME_EMPTY", "goal-bound parameter name is empty"
                )
            if source not in _GOAL_FIELD_BINDINGS:
                raise SelfAuthoringBehaviorError(
                    "SELF_AUTHORING_GOAL_FIELD_UNSUPPORTED",
                    f"unsupported goal parameter source: {source!r}",
                )

    @classmethod
    def from_dict(cls, payload: Any) -> "SelfAuthoringActionAffordance":
        if not isinstance(payload, dict):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ACTION_AFFORDANCE_REQUIRED",
                "environment seed must declare action_affordance",
            )
        allowed = {"required_tags", "goal_parameter_bindings", "literal_params"}
        extra = sorted(set(payload) - allowed)
        if extra:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ACTION_AFFORDANCE_ADDITIONAL_FIELD", ",".join(extra)
            )
        tags = payload.get("required_tags", [])
        bindings = payload.get("goal_parameter_bindings", {})
        literals = payload.get("literal_params", {})
        if not isinstance(tags, list) or any(not isinstance(item, str) for item in tags):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ACTION_TAGS_INVALID", "required_tags must be a string array"
            )
        if not isinstance(bindings, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in bindings.items()):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ACTION_GOAL_BINDINGS_INVALID",
                "goal_parameter_bindings must be a string-to-string object",
            )
        if not isinstance(literals, dict):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ACTION_LITERAL_PARAMS_INVALID", "literal_params must be an object"
            )
        return cls(
            required_tags=_stable_tuple(tags),
            goal_parameter_bindings=tuple(sorted((_stable_text(k), _stable_text(v)) for k, v in bindings.items())),
            literal_params=tuple(sorted((str(k), deepcopy(v)) for k, v in literals.items())),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "required_tags": list(self.required_tags),
            "goal_parameter_bindings": {name: source for name, source in self.goal_parameter_bindings},
            "literal_params": {name: deepcopy(value) for name, value in self.literal_params},
        }


@dataclass(frozen=True, slots=True)
class SelfAuthoringEnvironmentContract:
    contract_id: str
    composition_family: str
    allowed_goal_intents: tuple[str, ...]
    allowed_side_effect_policies: tuple[str, ...]
    action_affordance: SelfAuthoringActionAffordance
    verification: SelfAuthoringVerificationContract
    success_message: str = "SELF_AUTHORED_GOAL_VERIFIED"
    failure_reason: str = "SELF_AUTHORED_POSTCONDITION_FAILED"
    schema: str = SELF_AUTHORING_ENVIRONMENT_SCHEMA

    def __post_init__(self) -> None:
        if not _stable_text(self.contract_id):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ENVIRONMENT_ID_EMPTY", "environment contract_id is empty"
            )
        if self.composition_family not in _SUPPORTED_COMPOSITION_FAMILIES:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_COMPOSITION_FAMILY_UNSUPPORTED", self.composition_family
            )
        if not self.allowed_goal_intents:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ALLOWED_INTENTS_EMPTY", "allowed_goal_intents is empty"
            )
        if not self.allowed_side_effect_policies:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ALLOWED_SIDE_EFFECTS_EMPTY", "allowed_side_effect_policies is empty"
            )
        unknown = set(self.allowed_side_effect_policies) - REQUEST_SIDE_EFFECT_CLASSES
        if unknown:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_SIDE_EFFECT_UNSUPPORTED", ",".join(sorted(unknown))
            )

    @classmethod
    def from_seed_project(cls, project: Any) -> "SelfAuthoringEnvironmentContract":
        payload = dict(getattr(project, "meta", {}) or {}).get("self_authoring_environment_contract")
        if not isinstance(payload, dict):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ENVIRONMENT_CONTRACT_MISSING",
                "seed Blueprint meta.self_authoring_environment_contract is required",
            )
        allowed = {
            "schema",
            "contract_id",
            "composition_family",
            "allowed_goal_intents",
            "allowed_side_effect_policies",
            "action_affordance",
            "verification",
            "success_message",
            "failure_reason",
        }
        extra = sorted(set(payload) - allowed)
        if extra:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ENVIRONMENT_ADDITIONAL_FIELD", ",".join(extra)
            )
        if _stable_text(payload.get("schema")) != SELF_AUTHORING_ENVIRONMENT_SCHEMA:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ENVIRONMENT_SCHEMA_INVALID", _stable_text(payload.get("schema"))
            )
        intents = payload.get("allowed_goal_intents", [])
        effects = payload.get("allowed_side_effect_policies", [])
        if not isinstance(intents, list) or any(not isinstance(item, str) for item in intents):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ALLOWED_INTENTS_INVALID", "allowed_goal_intents must be a string array"
            )
        if not isinstance(effects, list) or any(not isinstance(item, str) for item in effects):
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_ALLOWED_SIDE_EFFECTS_INVALID",
                "allowed_side_effect_policies must be a string array",
            )
        return cls(
            contract_id=_stable_text(payload.get("contract_id")),
            composition_family=_stable_text(payload.get("composition_family")),
            allowed_goal_intents=_stable_tuple(intents),
            allowed_side_effect_policies=_stable_tuple(effects),
            action_affordance=SelfAuthoringActionAffordance.from_dict(payload.get("action_affordance")),
            verification=SelfAuthoringVerificationContract.from_dict(payload.get("verification")),
            success_message=_stable_text(payload.get("success_message")) or "SELF_AUTHORED_GOAL_VERIFIED",
            failure_reason=_stable_text(payload.get("failure_reason")) or "SELF_AUTHORED_POSTCONDITION_FAILED",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract_id": self.contract_id,
            "composition_family": self.composition_family,
            "allowed_goal_intents": list(self.allowed_goal_intents),
            "allowed_side_effect_policies": list(self.allowed_side_effect_policies),
            "action_affordance": self.action_affordance.to_dict(),
            "verification": self.verification.to_dict(),
            "success_message": self.success_message,
            "failure_reason": self.failure_reason,
        }


@dataclass(slots=True)
class SelfAuthoringBehaviorDraftResult:
    goal_id: str
    environment_contract_id: str
    catalog: CapabilityCatalogSnapshot
    query: CapabilityQuery
    proposal: CompositionProposal
    recipe: BlueprintDraftRecipe
    draft: MaterializedBlueprintDraft
    saved_path: Path
    selected_action_capability_id: str
    selected_action_runtime_op: str
    schema: str = SELF_AUTHORING_RESULT_SCHEMA
    contract: str = SELF_AUTHORING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "goal_id": self.goal_id,
            "environment_contract_id": self.environment_contract_id,
            "catalog_revision": self.catalog.catalog_revision,
            "query": self.query.to_dict(),
            "proposal": self.proposal.to_dict(),
            "recipe": self.recipe.to_dict(),
            "draft": self.draft.to_dict(),
            "saved_path": self.saved_path.as_posix(),
            "selected_action_capability_id": self.selected_action_capability_id,
            "selected_action_runtime_op": self.selected_action_runtime_op,
            "planner_generated_runtime_plan": False,
            "planner_created_runner": False,
            "planner_direct_input": False,
            "planner_side_effect_authority": False,
            "planner_shell_authority": False,
            "planner_strategy_memory_write": False,
            "new_bottom_level_capability": False,
        }


def _resource_value(project: Any, resource_type: str) -> dict[str, Any]:
    matches = [item for item in list(getattr(project, "resources", []) or []) if item.resource_type == resource_type]
    if len(matches) != 1:
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_SEED_RESOURCE_REQUIRED_OR_AMBIGUOUS",
            f"seed requires exactly one {resource_type!r} resource, found {len(matches)}",
        )
    return dict(matches[0].value or {})


def _validate_goal_against_seed(
    goal: dict[str, Any],
    environment: SelfAuthoringEnvironmentContract,
    seed_project: Any,
) -> None:
    intent = _stable_text(goal.get("intent"))
    side_effect = _stable_text(goal.get("side_effect_policy"))
    if intent not in set(environment.allowed_goal_intents):
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_GOAL_INTENT_NOT_ALLOWED", intent
        )
    if side_effect not in set(environment.allowed_side_effect_policies):
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_GOAL_SIDE_EFFECT_NOT_ALLOWED", side_effect
        )

    target = dict(goal.get("target", {}) or {})
    if _stable_text(target.get("kind")) != "window":
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_TARGET_KIND_UNSUPPORTED", _stable_text(target.get("kind"))
        )
    requested_title = _stable_text(target.get("title_contains"))
    if not requested_title:
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_TARGET_TITLE_REQUIRED", "admitted window goal must preserve title_contains"
        )
    binding = _resource_value(seed_project, "window_binding")
    title_match = dict(binding.get("title_match", {}) or {})
    seed_title = _stable_text(title_match.get("value"))
    mode = _stable_text(title_match.get("mode"))
    if not seed_title:
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_SEED_WINDOW_TITLE_EMPTY", "seed window_binding has no title match value"
        )
    if mode == "exact":
        title_ok = requested_title == seed_title
    elif mode == "contains":
        title_ok = requested_title in seed_title or seed_title in requested_title
    else:
        title_ok = False
    if not title_ok:
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_GOAL_SEED_TARGET_MISMATCH",
            f"admitted title {requested_title!r} does not match seed binding {mode}:{seed_title!r}",
        )


def validate_goal_against_self_authoring_seed(
    goal: dict[str, Any],
    environment: SelfAuthoringEnvironmentContract,
    seed_project: Any,
) -> None:
    """Public fail-closed compatibility check shared by self-authoring and learned reuse."""

    _validate_goal_against_seed(goal, environment, seed_project)


def _goal_value(goal: dict[str, Any], source: str) -> Any:
    if source == "requested_state":
        value = goal.get("requested_state", "")
        if not isinstance(value, str) or not value:
            raise SelfAuthoringBehaviorError(
                "SELF_AUTHORING_GOAL_BOUND_VALUE_EMPTY", "requested_state must be non-empty text"
            )
        return value
    raise SelfAuthoringBehaviorError("SELF_AUTHORING_GOAL_FIELD_UNSUPPORTED", source)


def _action_params(
    goal: dict[str, Any],
    affordance: SelfAuthoringActionAffordance,
) -> dict[str, Any]:
    params = {name: deepcopy(value) for name, value in affordance.literal_params}
    for name, source in affordance.goal_parameter_bindings:
        params[name] = deepcopy(_goal_value(goal, source))
    return params


def _filter_action_discovery_matches(
    discovery: CapabilityDiscoveryResult,
    catalog: CapabilityCatalogSnapshot,
    registry: NodeRegistry,
    *,
    environment: SelfAuthoringEnvironmentContract,
    goal: dict[str, Any],
    seed_project: Any,
) -> tuple[CapabilityDiscoveryResult, CapabilityDescriptor | None, str, dict[str, Any]]:
    """Refine typed tag discovery using ParamSpec and host-owned policy facts.

    Phase 12B provides the typed discovery boundary.  This refinement does not
    grant authority: it only removes matches that cannot accept the admitted
    goal parameters or whose runtime op is not already allowed by the seed's
    supervised input policy.  Missing/ambiguous results remain typed
    ``CapabilityGap`` facts.
    """

    descriptors = {item.descriptor_id: item for item in catalog.descriptors}
    params = _action_params(goal, environment.action_affordance)
    policy = _resource_value(seed_project, "supervised_desktop_io_policy")
    allowed_actions = {
        _stable_text(item)
        for item in list(policy.get("allowed_actions", []) or [])
        if _stable_text(item)
    }
    accepted: list[tuple[CapabilityMatch, CapabilityDescriptor, str]] = []
    for match in discovery.matches_for("action"):
        descriptor = descriptors.get(match.descriptor_id)
        if descriptor is None or descriptor.source_kind != SOURCE_NODE_SPEC:
            continue
        spec = registry.get(descriptor.source_identity)
        if spec.runtime is None:
            continue
        runtime_op = _stable_text(spec.runtime.op)
        if runtime_op not in allowed_actions:
            continue
        declared = {item.name: item for item in spec.params}
        if not set(params).issubset(set(declared)):
            continue
        invalid = any(validate_param_value(declared[name], value) for name, value in params.items())
        if invalid:
            continue
        if any(
            param.required and param.name not in params and param.default is None
            for param in spec.params
        ):
            continue
        accepted.append((match, descriptor, runtime_op))

    non_action_matches = tuple(item for item in discovery.matches if item.requirement_id != "action")
    non_action_gaps = tuple(item for item in discovery.gaps if item.requirement_id != "action")
    if not accepted:
        gap = CapabilityGap(
            requirement_id="action",
            code="CAPABILITY_GAP_ACTION_AFFORDANCE_UNSATISFIED",
            detail=(
                "typed tag matches exist only if they also accept admitted goal ParamSpec values "
                "and an action already permitted by the host/user seed policy"
            ),
        )
        return (
            CapabilityDiscoveryResult(
                query_id=discovery.query_id,
                catalog_revision=discovery.catalog_revision,
                matches=non_action_matches,
                gaps=non_action_gaps + (gap,),
            ),
            None,
            "",
            params,
        )
    if len(accepted) != 1:
        gap = CapabilityGap(
            requirement_id="action",
            code="CAPABILITY_GAP_ACTION_AFFORDANCE_AMBIGUOUS",
            detail="multiple approved capabilities satisfy the same typed action affordance: "
            + ",".join(item[1].capability_id for item in accepted),
        )
        return (
            CapabilityDiscoveryResult(
                query_id=discovery.query_id,
                catalog_revision=discovery.catalog_revision,
                matches=non_action_matches,
                gaps=non_action_gaps + (gap,),
            ),
            None,
            "",
            params,
        )

    match, descriptor, runtime_op = accepted[0]
    return (
        CapabilityDiscoveryResult(
            query_id=discovery.query_id,
            catalog_revision=discovery.catalog_revision,
            matches=non_action_matches + (match,),
            gaps=non_action_gaps,
        ),
        descriptor,
        runtime_op,
        params,
    )


def _require_exact_nodespec(requirement_id: str, capability_id: str) -> CapabilityRequirement:
    return CapabilityRequirement.create(
        requirement_id,
        capability_id=capability_id,
        accepted_source_kinds=[SOURCE_NODE_SPEC],
        require_runtime_mapping=True,
    )


def _pick_unique_scaffold(
    catalog: CapabilityCatalogSnapshot,
    registry: NodeRegistry,
    *,
    required_tags: Iterable[str],
    required_param_names: Iterable[str] = (),
    required_exec_outputs: Iterable[str] = (),
) -> CapabilityDescriptor:
    tags = set(_stable_tuple(required_tags))
    param_names = set(_stable_tuple(required_param_names))
    exec_outputs = set(_stable_tuple(required_exec_outputs))
    matches: list[CapabilityDescriptor] = []
    for descriptor in catalog.descriptors:
        if descriptor.source_kind != SOURCE_NODE_SPEC or not tags.issubset(set(descriptor.semantic_tags)):
            continue
        spec = registry.get(descriptor.source_identity)
        if spec.runtime is None:
            continue
        if not param_names.issubset({item.name for item in spec.params}):
            continue
        if not exec_outputs.issubset({item.name for item in spec.outputs if item.layer == "exec"}):
            continue
        matches.append(descriptor)
    matches.sort(key=lambda item: item.descriptor_id)
    if len(matches) != 1:
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_SCAFFOLD_CAPABILITY_NOT_UNIQUE",
            f"tags={sorted(tags)} params={sorted(param_names)} outputs={sorted(exec_outputs)} matches={[item.capability_id for item in matches]}",
        )
    return matches[0]


def compose_self_authored_behavior(
    admitted_goal_request: dict[str, Any],
    registry: NodeRegistry,
    *,
    seed_blueprint_path: str | Path,
    target_path: str | Path,
) -> SelfAuthoringBehaviorDraftResult:
    """Compose and save a normal Blueprint v2 behavior draft, then stop.

    ``admitted_goal_request`` must already be the immutable/canonical Phase 11
    semantic boundary.  Re-canonicalization here is a defensive equality check,
    not a second admission authority.
    """

    canonical_goal = canonicalize_environment_goal_request(admitted_goal_request)
    if canonical_goal != admitted_goal_request:
        raise SelfAuthoringBehaviorError(
            "SELF_AUTHORING_GOAL_NOT_CANONICAL",
            "self-authoring requires the exact admitted canonical EnvironmentGoalRequest",
        )
    goal = deepcopy(dict(canonical_goal))
    seed = load_blueprint_draft_seed(seed_blueprint_path, registry)
    environment = SelfAuthoringEnvironmentContract.from_seed_project(seed.project)
    validate_goal_against_self_authoring_seed(goal, environment, seed.project)

    catalog = build_capability_catalog_snapshot(registry)

    # Generic verified-side-effect scaffold.  These are discovered by semantic
    # capability/parameter contracts rather than page/task identity.
    wait_descriptor = _pick_unique_scaffold(
        catalog,
        registry,
        required_tags=["wait", "consumes_time"],
        required_param_names=["seconds"],
        required_exec_outputs=["success", "failure"],
    )
    scene_descriptor = _pick_unique_scaffold(
        catalog,
        registry,
        required_tags=["scene_state_source", "no_input"],
        required_param_names=["required_fresh"],
        required_exec_outputs=["success", "failure"],
    )
    condition_descriptor = _pick_unique_scaffold(
        catalog,
        registry,
        required_tags=["scene_state_condition", "no_input"],
        required_param_names=["path", "operator", "expected", "require_fresh"],
        required_exec_outputs=["true", "false", "failure"],
    )
    # core.log/core.fail are stable platform terminal/debug primitives, not
    # environment-specific behaviors.  They are still routed through Phase 12B
    # typed discovery/proposal as ordinary NodeSpecs.
    terminal_by_id = {
        item.capability_id: item
        for item in catalog.descriptors
        if item.source_kind == SOURCE_NODE_SPEC and item.capability_id in {"core.log", "core.fail"}
    }
    if set(terminal_by_id) != {"core.log", "core.fail"}:
        raise SelfAuthoringBehaviorError(
            "CAPABILITY_GAP_TERMINAL_PRIMITIVE_MISSING",
            "canonical core.log/core.fail terminal primitives are required",
        )
    success_descriptor = terminal_by_id["core.log"]
    failure_descriptor = terminal_by_id["core.fail"]

    query = CapabilityQuery(
        query_id=_digest(
            "capability_query",
            {
                "goal_id": goal.get("goal_id", ""),
                "environment_contract_id": environment.contract_id,
                "seed_sha256": seed.source_sha256,
                "action_required_tags": list(environment.action_affordance.required_tags),
            },
        ),
        goal_id=_stable_text(goal.get("goal_id")),
        requirements=(
            CapabilityRequirement.create(
                "action",
                required_tags=environment.action_affordance.required_tags,
                accepted_source_kinds=[SOURCE_NODE_SPEC],
                require_runtime_mapping=True,
            ),
            _require_exact_nodespec("settle", wait_descriptor.capability_id),
            _require_exact_nodespec("observe", scene_descriptor.capability_id),
            _require_exact_nodespec("verify", condition_descriptor.capability_id),
            _require_exact_nodespec("success_terminal", success_descriptor.capability_id),
            _require_exact_nodespec("failure_terminal", failure_descriptor.capability_id),
        ),
        max_matches_per_requirement=16,
    )
    raw_discovery = discover_capabilities(query, catalog)
    discovery, action_descriptor, action_runtime_op, action_params = _filter_action_discovery_matches(
        raw_discovery,
        catalog,
        registry,
        environment=environment,
        goal=goal,
        seed_project=seed.project,
    )
    proposal = propose_composition(query, catalog, discovery=discovery)
    if not proposal.ready_for_blueprint_draft or action_descriptor is None:
        first_gap = proposal.gaps[0] if proposal.gaps else None
        raise SelfAuthoringBehaviorError(
            first_gap.code if first_gap is not None else "CAPABILITY_GAP_SELF_AUTHORING_PROPOSAL_INCOMPLETE",
            first_gap.detail if first_gap is not None else _canonical_json(proposal.to_dict()),
        )

    verification = environment.verification
    recipe = BlueprintDraftRecipe(
        recipe_id=_digest(
            "self_authoring_recipe",
            {
                "goal_id": goal.get("goal_id", ""),
                "proposal_id": proposal.proposal_id,
                "verification": verification.to_dict(),
            },
        ),
        project_name=f"Self-authored · {_stable_text(goal.get('intent')) or 'goal'} · {_stable_text(goal.get('goal_id'))[-8:]}",
        entry_requirement_id="action",
        objects=(
            BlueprintDraftObjectSpec.create(
                "action", "authored_action", title="Self-authored Action", params=action_params, x=-520, y=0
            ),
            BlueprintDraftObjectSpec.create(
                "settle", "authored_settle", title="Post-action Settle", params={"seconds": verification.settle_seconds}, x=-220, y=0
            ),
            BlueprintDraftObjectSpec.create(
                "observe", "authored_observe", title="Fresh Post-action Observation",
                params={"source_id": f"self_authoring:{environment.contract_id}", "required_fresh": True}, x=80, y=0
            ),
            BlueprintDraftObjectSpec.create(
                "verify", "authored_verify", title="Verify Requested Effect",
                params={
                    "path": verification.scene_path,
                    "operator": verification.operator,
                    "expected": deepcopy(verification.expected),
                    "require_fresh": bool(verification.require_fresh),
                }, x=380, y=0
            ),
            BlueprintDraftObjectSpec.create(
                "success_terminal", "authored_success", title="Verified Success",
                params={"message": environment.success_message}, x=700, y=-120
            ),
            BlueprintDraftObjectSpec.create(
                "failure_terminal", "authored_failure", title="Fail Closed",
                params={"reason": environment.failure_reason}, x=700, y=150
            ),
        ),
        edges=(
            BlueprintDraftEdgeSpec("authored_e_action_settle", "exec", "action", "success", "settle", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_action_cancel", "exec", "action", "cancelled_before_issue", "failure_terminal", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_action_failure", "exec", "action", "failure", "failure_terminal", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_settle_observe", "exec", "settle", "success", "observe", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_settle_failure", "exec", "settle", "failure", "failure_terminal", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_observe_verify", "exec", "observe", "success", "verify", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_observe_failure", "exec", "observe", "failure", "failure_terminal", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_scene_data", "data", "observe", "scene_state", "verify", "scene_state"),
            BlueprintDraftEdgeSpec("authored_e_verify_true", "exec", "verify", "true", "success_terminal", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_verify_false", "exec", "verify", "false", "failure_terminal", "exec_in"),
            BlueprintDraftEdgeSpec("authored_e_verify_failure", "exec", "verify", "failure", "failure_terminal", "exec_in"),
        ),
    )

    try:
        draft = materialize_blueprint_draft(
            proposal,
            catalog,
            recipe,
            registry,
            target_path=target_path,
            seed_blueprint_path=seed.source_path,
        )
        saved_path = save_materialized_blueprint_draft(draft, registry)
    except BlueprintDraftAuthoringError as exc:
        raise SelfAuthoringBehaviorError(exc.code, exc.detail) from exc


    return SelfAuthoringBehaviorDraftResult(
        goal_id=_stable_text(goal.get("goal_id")),
        environment_contract_id=environment.contract_id,
        catalog=catalog,
        query=query,
        proposal=proposal,
        recipe=recipe,
        draft=draft,
        saved_path=saved_path,
        selected_action_capability_id=action_descriptor.capability_id,
        selected_action_runtime_op=action_runtime_op,
    )


__all__ = [
    "SELF_AUTHORING_ENVIRONMENT_SCHEMA",
    "SELF_AUTHORING_RESULT_SCHEMA",
    "SELF_AUTHORING_CONTRACT",
    "SelfAuthoringBehaviorError",
    "SelfAuthoringVerificationContract",
    "SelfAuthoringActionAffordance",
    "SelfAuthoringEnvironmentContract",
    "SelfAuthoringBehaviorDraftResult",
    "validate_goal_against_self_authoring_seed",
    "compose_self_authored_behavior",
]


def discover_interaction(*, switch_goal=None, candidates, authorized, **options):
    if switch_goal is not None:
        if authorized is not True or not 1 <= len(candidates) <= 6:
            raise ValueError("EXPLORATION_REVIEW_REQUIRED")
        return (yield from _discover_switches(tuple(candidates), switch_goal))
    return (yield from _discover_visual_interaction(candidates=candidates, authorized=authorized, **options))


def _discover_visual_interaction(
    *,
    candidates,
    reversible_keys,
    approach_key,
    leave_key,
    instance_ids,
    prompt_path=None,
    movement_keys=(),
    effect_path,
    max_actions,
    timeout_s,
    authorized,
    irreversible_keys=(),
):
    """Yield dry-run probe blueprints. Only the caller's canonical host runs them.

    Each response is (RuntimeRunResult, terminal_cleanup_receipt). No input or
    persistence port is available here. Failure leaves no reusable hypothesis.
    """
    import time
    from automation_studio.action_effect_verification import canonical_result_verification
    from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Edge, BlueprintV2Project
    from automation_studio.observation_barrier import frame_identity_from_scene_state, identity_is_complete

    if (
        authorized is not True
        or len(instance_ids) != 2
        or len(set(instance_ids)) != 2
        or {approach_key, leave_key, *candidates}.intersection(irreversible_keys)
        or type(max_actions) is not int
        or not 1 <= max_actions <= 32
        or not 0 < timeout_s <= 120
        or not 1 <= len(candidates) <= 6
        or not {approach_key, leave_key, *candidates} <= set(reversible_keys)
        or set(candidates) & {approach_key, leave_key}
    ):
        raise ValueError("EXPLORATION_REVIEW_REQUIRED")
    prompt_path = prompt_path or "perception.visual_cue"
    if movement_keys and set(movement_keys) != {approach_key, leave_key}:
        raise ValueError("EXPLORATION_MOVEMENT_PAIR_REQUIRED")
    deadline = time.monotonic() + timeout_s
    evidence = []
    actions = 0
    winner = None

    signatures = []
    visited_runs = set()
    for instance in instance_ids:
        identity = None

        def request(key="", *, verify=False, near=False):
            nonlocal actions, identity
            if time.monotonic() >= deadline or (key and actions >= max_actions):
                raise ValueError("EXPLORATION_BUDGET_EXHAUSTED")
            actions += int(bool(key))
            nodes = []
            edges = []

            def add(name, spec, **params):
                if nodes:
                    edges.append(
                        BlueprintV2Edge("to_" + name, "exec", nodes[-1].id, "success", name, "exec_in")
                    )
                nodes.append(BlueprintV2Node(name, spec, params=params))

            for i in range(4):
                add("view" + str(i), "orchestrator.scene_state_source", required_fresh=True)
            if key:
                add(
                    "condition",
                    "logic.scene_state_path_condition",
                    path=prompt_path,
                    operator="==",
                    expected=near,
                )
                nodes.append(BlueprintV2Node("quiet", "logic.scene_state_path_condition",
                                             params=dict(path=effect_path, operator="==", expected=False)))
                nodes.append(BlueprintV2Node("probe", "input.key_press", params=dict(key=key, duration=0.04)))
                edges.extend(
                    [
                        BlueprintV2Edge("prompt", "data", "view3", "scene_state", "condition", "scene_state"),
                        BlueprintV2Edge("ready", "exec", "condition", "true", "quiet", "exec_in"),
                        BlueprintV2Edge("idle", "data", "view3", "scene_state", "quiet", "scene_state"),
                        BlueprintV2Edge("safe", "exec", "quiet", "true", "probe", "exec_in"),
                    ]
                )
            if verify:
                add(
                    "effect",
                    "perception.verify_action_effect",
                    effect_kind="scene_path_equals",
                    scene_path=effect_path,
                    expected_value=True,
                    timeout_ms=450,
                )
                nodes.append(BlueprintV2Node("negative", "core.fail", params={"reason": "PROBE_NO_EFFECT"}))
                edges.append(BlueprintV2Edge("miss", "exec", "effect", "timeout", "negative", "exec_in"))
                for source, port in (("view3", "scene_state"), ("probe", "action_receipt")):
                    edges.append(BlueprintV2Edge(port, "data", source, port, "effect", port))
            p = BlueprintV2Project(
                name="hypothesis",
                entry_node="view0",
                nodes=nodes,
                edges=edges,
                settings={"dry_run": True, "real_input": False, "run_timeout_ms": 2000},
            )
            result, cleanup = yield instance, p
            if (
                key
                and "probe" not in result.visited
                or not cleanup.get("cleanup_complete")
                or not cleanup.get("terminal_input_release_confirmed")
                or result.run_id in visited_runs
                or time.monotonic() >= deadline
                or (not verify and not result.ok)
            ):
                raise ValueError("PROBE_INCOMPLETE_REVIEW_REQUIRED")
            visited_runs.add(result.run_id)
            views = [result.data_outputs.get("view" + str(i), {}).get("scene_state", {}) for i in range(4)]
            stamp = 0.0
            prev_fid = None
            for view in views:
                current = frame_identity_from_scene_state(view)
                captured = (
                    view.get("perception", {}).get("frame_manifest", {}).get("captured_at_monotonic", 0.0)
                )
                fid = str(view.get("frame_id", ""))
                if (
                    not view.get("fresh")
                    or not fid
                    or not identity_is_complete(current)
                    or captured <= 0.0
                    or captured < stamp
                    or (captured == stamp and fid == prev_fid)
                    or identity is not None
                    and current != identity
                ):
                    raise ValueError("PROBE_OBSERVATION_UNKNOWN")
                stamp, prev_fid, identity = captured, fid, current

            def fact(scene, path):
                group, field = path.split(".", 1)
                return scene.get(group, {}).get(field)

            if (any(fact(v, effect_path) is not False for v in views[1:])
                    or len({fact(v, prompt_path) for v in views}) != 1):
                raise ValueError("PROBE_BASELINE_UNSTABLE")
            ready = fact(views[-1], prompt_path)
            if type(ready) is not bool:
                raise ValueError("PROBE_OBSERVATION_UNKNOWN")
            state = "OBSERVED"
            if verify:
                state = canonical_result_verification(result, run_id=result.run_id, project=p)[0]
                sample = result.data_outputs.get("effect", {}).get("result", {})
                if sample.get("reason") == "UNATTRIBUTED_SCREEN_CHANGE" and near and sample.get("effect_signature"):
                    state = "CANDIDATE"
                if state not in ("CANDIDATE", "VERIFIED", "REJECTED") or (state == "VERIFIED" and not result.ok):
                    raise ValueError("PROBE_EFFECT_UNKNOWN_REVIEW_REQUIRED")
            evidence.append(dict(instance=instance, run_id=result.run_id, key=key, ready=ready, state=state,
                                 **({"region": sample["effect_region"], "signature": sample["effect_signature"]}
                                    if state == "CANDIDATE" else {})))
            return views[-1], ready, state, result.data_outputs.get("effect", {}).get("result", {})

        view, ready, _, _ = yield from request()
        if ready:
            raise ValueError("DISTANT_CONTROL_REQUIRED")
        rejected = []
        stagnant = 0
        while not ready:
            previous = view["perception"].get("target_area")
            yield from request(approach_key)
            view, ready, _, _ = yield from request()
            area = view["perception"].get("target_area")
            if not ready:
                stagnant = stagnant + 1 if not previous or not area or area <= previous else 0
                if stagnant >= 2:
                    rejected.append(approach_key)
                    if not movement_keys or leave_key in rejected:
                        raise ValueError("PROBE_NO_PROGRESS:" + ",".join(rejected))
                    other = _experiment_order(movement_keys, {k: False for k in rejected})
                    if not other:
                        raise ValueError("PROBE_NO_PROGRESS:" + ",".join(rejected))
                    approach_key, leave_key = other, approach_key
                    stagnant = 0
        # Establish a reversible cue before trying any interaction key.
        yield from request(leave_key, near=True)
        _, ready, _, _ = yield from request()
        if ready:
            raise ValueError("PROBE_CUE_NOT_REVERSIBLE")
        for key in [winner] if winner else candidates:
            _, ready, state, _ = yield from request(key, verify=True)
            if ready or state != "REJECTED":
                raise ValueError("PROBE_PRECONDITION_NOT_CONFIRMED")
        yield from request(approach_key)
        for key in [winner] if winner else candidates:
            _, near, state, effect = yield from request(key, verify=True, near=True)
            if not near:
                raise ValueError("PROBE_PRECONDITION_CHANGED")
            if state == "CANDIDATE":
                signatures.append((effect["effect_signature"], effect["effect_region"]))
                winner = key
                break
        else:
            raise ValueError("NO_CONFIRMED_INTERACTION")
        yield from request(leave_key, near=True)
        after, ready, _, _ = yield from request()
        region = effect.get("effect_region")
        if (
            ready
            or not region
            or not any(
                list(region) in [list(box) for box in o["source_metadata"].get("components", ())]
                for o in after["observations"].values()
                if o["output"].get("scene_path") == effect_path
            )
        ):
            raise ValueError("PROBE_PERSISTENCE_UNCONFIRMED")
    anchor = [a if a == b else None for a, b in zip(signatures[0][1][:2], signatures[1][1][:2])]
    if signatures[0][0] != signatures[1][0] or anchor.count(None) != 1:
        raise ValueError("PROBE_AMBIGUOUS_EFFECT_REVIEW_REQUIRED")
    return dict(
        signature=dict(features=signatures[0][0], anchor=anchor),
        key=winner, prompt_path=prompt_path, effect_path=effect_path, actions=actions, evidence=evidence
    )


def propose_discovered_interaction(
    discovery, *, target, store, repository=None, seed=None, capability_id=None, environment=None, learning_scope_id=None, created_at_ms=None
):
    """Fill a host-supplied bounded interaction seed. No publication or input authority."""
    if "sequence" in discovery:
        p, metadata = _switch_blueprint(discovery, target, repository)
        assets = _attach_goal_observation(p, discovery["observation"], discovery["target"], target)
        capability_id = _digest("interaction", [metadata["applicability"], discovery["target"]])
        terminal = "done"
        title = p.name
        reason = "静默对照与复验一致，仍须审阅、实跑并验证目标。"
    else:
        return _visual_proposal(discovery, target, store, seed, capability_id, environment, learning_scope_id, created_at_ms)
    preview, _, _ = _export_interaction(p, metadata, capability_id, terminal, title, target)
    return store.create_proposal(target, [], preview, title=title, reason=reason, source="self_authoring",
                                 proposal_kind="new_blueprint", step_evidence=discovery["evidence"], composition_assets=assets)


def _visual_proposal(discovery, target, store, seed, capability_id, environment, learning_scope_id, created_at_ms):
    from dataclasses import replace
    from tempfile import TemporaryDirectory
    from automation_studio.blueprint_v2 import save_blueprint_v2
    from automation_studio.learned_capability_manifest import build_promoted_learned_capability_manifest

    verified = [
        r
        for r in discovery["evidence"]
        if r["state"] == "CANDIDATE" and r["ready"] and r["key"] == discovery["key"]
    ]
    if len({r["instance"] for r in verified}) != 2 or len({r["run_id"] for r in verified}) != 2:
        raise ValueError("INDEPENDENT_CONFIRMATION_REQUIRED")
    p = deepcopy(seed)
    (verify,) = [n for n in p.nodes if n.spec == "perception.verify_action_effect"]
    (condition,) = [n for n in p.nodes if n.spec == "logic.scene_state_path_condition"]
    (action,) = [e.src_node for e in p.edges if e.dst_node == verify.id and e.dst_port == "action_receipt"]
    (terminal,) = [e.dst_node for e in p.edges if e.src_node == verify.id and e.src_port == "success"]
    p.node_map()[action].params["key"] = discovery["key"]
    condition.params["path"] = discovery["prompt_path"]
    verify.params.update(scene_path=discovery["effect_path"], change_signature=discovery["signature"],
                         calibration_source="")
    preview, revision, interface = _export_interaction(p, {"side_effect_policy": "SEND_INPUT"}, capability_id, terminal, capability_id, target)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / target.name
        save_blueprint_v2(preview["candidate"], path)
        draft = build_promoted_learned_capability_manifest(
            project=preview["candidate"],
            blueprint_path=path,
            capability_id=capability_id,
            behavior_revision_id=revision,
            learning_scope_id=learning_scope_id,
            goal_id=capability_id,
            environment_contract={
                **environment,
                "composition_family": "bounded_dynamic",
                "allowed_side_effect_policies": ["SEND_INPUT"],
                "verification": dict(scene_path=discovery["effect_path"], operator="eq", expected=True),
            },
            source_blueprint_sha256=sha256(path.read_bytes()).hexdigest(),
            source_behavior_definition_digest=revision,
            source_catalog_revision=interface.revision_or_hash,
            promotion_policy_id="review_required",
            evidence_ids=[r["run_id"] for r in verified],
            created_at_ms=created_at_ms,
        )
    proposal = store.create_proposal(
        target,
        [],
        preview,
        proposal_kind="new_blueprint",
        source="self_authoring",
        title=capability_id,
        reason="两处独立试探通过。保存后仍需实跑验效与人工批准。",
        step_evidence=discovery["evidence"],
    )
    return proposal, replace(draft, admission_state="draft")


def _experiment_order(options, outcomes):
    """One mutually exclusive row per experiment plus the null hypothesis."""
    from automation_studio.cognitive_state import (
        create_cognitive_state, WorldHypothesisSpec, ScoutQuestionSpec, update_belief_state,
    )

    names = {f"probe{i:02d}": option for i, option in enumerate(options)}
    trials = {name: outcomes[value] for name, value in names.items() if value in outcomes}
    belief = update_belief_state(
        create_cognitive_state(goal_ref="interaction.discovery"),
        scene_state={"fresh": True, "trials": trials},
        hypotheses=[WorldHypothesisSpec(
            choice, choice, 1.0, {"trials." + name: name == choice for name in names}
        ) for choice in (*names, "absent")],
        scout_questions=[ScoutQuestionSpec(name, name, ("trials." + name,), {})
                         for name in names if name not in trials],
    )
    return names.get(belief.recommended_question_id)


def explore_viewport(candidates, controls, report):
    """One reversible action at a time. Observations alone cannot publish a skill."""
    from automation_studio.temporal_scene_state import CARDINAL_TARGET_DIRECTIONS, ViewportSurvey

    def _moving_near_center(window):
        for frame in window:
            w, h = frame["size"]
            limit = min(w, h) / 3
            for ent in frame["entities"]:
                if ent["motion"] in ("moving_independent", "unknown"):
                    cx, cy = ent["center"]
                    if max(abs(cx - w / 2), abs(cy - h / 2)) < limit:
                        return True
        return False

    memory = ViewportSurvey()
    ids = {row["key"]: cid for cid, row in candidates.items()}
    moves = {CARDINAL_TARGET_DIRECTIONS[name]: ids[key] for name, key in controls.items()}
    probes = [cid for cid in candidates if cid not in moves.values()]
    direction = None
    attempted = {}
    expected_local = None
    samples, rid = yield None
    while True:
        local = memory.integrate(samples, direction)
        if expected_local is not None and set(local) != expected_local:
            for _ in range(2):
                if not _moving_near_center(samples):
                    break
                samples, _ = yield None
                local = memory.integrate(samples, None)
                if set(local) == expected_local:
                    break
            if set(local) != expected_local:
                raise ValueError("SURVEY_CHANGE_UNSTABLE")
        expected_local = None
        report.update(unknown_count=len(memory.tracks), reidentified=memory.reidentified,
                      avoided=len(memory.avoided), visited=len({memory.origin, *memory.routes.values()}),
                      inspected_no_affordance=list(memory.checked.values()).count("inspected_no_affordance"),
                      rejected_candidate=list(memory.checked.values()).count("rejected_candidate"))
        report["inspections"] = [
            dict(id=memory.tracks[k]["id"], state=v, proximity_cue=memory.tracks[k].get("proximity_cue", False))
            for k,v in memory.checked.items()]
        if all(s["goal"] for s in samples[-2:]):
            if not rid:
                raise ValueError("SURVEY_GOAL_ALREADY_PRESENT")
            return
        if any(s["goal"] for s in samples):
            raise ValueError("SURVEY_GOAL_UNSTABLE")
        centered = [k for k in local if max(abs(a-b) for a,b in zip(k, memory.origin)) <= min(k[2][:2])/2]
        if not centered and _moving_near_center(samples):
            for _ in range(2):
                samples, _ = yield None
                local = memory.integrate(samples, None)
                centered = [k for k in local if max(abs(a-b) for a,b in zip(k, memory.origin)) <= min(k[2][:2])/2]
                if centered:
                    break
        if len(centered) > 1:
            raise ValueError("SURVEY_AMBIGUOUS_SUBJECT")
        if centered and (subject := centered[0]) not in memory.checked:
            cues = [k for k in local if k != subject and local[k]["first"] == memory.generation]
            if len(local) > 1 and not cues and subject not in attempted:
                memory.landmarks[memory.origin] = set(local)
            if cues or (subject not in attempted and len(local) > 1 and local[subject]["first"] == memory.generation):
                local[subject]["proximity_cue"] = True
                attempted.setdefault(subject, {})
            if subject in attempted and len(attempted[subject]) < len(probes):
                cid = _experiment_order(probes, attempted[subject])
                # Quiet control followed by change, reversal and exact reproduction.
                quiet, _ = yield None
                quiet_local = memory.integrate(quiet, None)
                if set(quiet_local) != set(local) and _moving_near_center(quiet):
                    for _ in range(2):
                        quiet, _ = yield None
                        quiet_local = memory.integrate(quiet, None)
                        if set(quiet_local) == set(local):
                            break
                if set(quiet_local) != set(local) or any(s["goal"] for s in quiet):
                    raise ValueError("SURVEY_AMBIENT_CHANGE")
                samples, rid = yield cid
                if any(s["goal"] for s in samples):
                    raise ValueError("SURVEY_GOAL_DURING_PROBE")
                changed = memory.integrate(samples, None)
                if (subject not in changed or len(set(changed) ^ set(local)) > 1) and _moving_near_center(samples):
                    for _ in range(2):
                        samples, _ = yield None
                        changed = memory.integrate(samples, None)
                        if subject in changed and len(set(changed) ^ set(local)) <= 1:
                            break
                if subject not in changed or len(set(changed) ^ set(local)) > 1:
                    raise ValueError("SURVEY_AMBIGUOUS_CHANGE")
                if set(changed) == set(local):
                    attempted[subject][cid] = False
                else:
                    for expected in (local, changed):
                        samples, rid = yield cid
                        if any(s["goal"] for s in samples):
                            raise ValueError("SURVEY_NOT_REPRODUCIBLE")
                        check_local = memory.integrate(samples, None)
                        if set(check_local) != set(expected) and _moving_near_center(samples):
                            for _ in range(2):
                                samples, _ = yield None
                                check_local = memory.integrate(samples, None)
                                if set(check_local) == set(expected):
                                    break
                        if set(check_local) != set(expected):
                            raise ValueError("SURVEY_NOT_REPRODUCIBLE")
                    memory.checked[subject] = "observed_change"
                    report["local_change_run_id"] = rid
                    memory.schedule_rechecks()
                expected_local = set(changed)
                samples, rid = yield None
                direction = None
                continue
            memory.checked[subject] = ("rejected_candidate" if subject in attempted else "inspected_no_affordance")
        direction = memory.next_move(moves)
        if direction is None:
            raise ValueError("SURVEY_FRONTIERS_EXHAUSTED")
        samples, rid = yield moves[direction]


def _discover_switches(candidates, target):
    """Yield approved atom IDs, never keys. The host supplies settled, fresh observations."""
    from itertools import permutations

    baseline, _ = yield None
    if any(baseline.values()):
        raise ValueError("EXPLORATION_NEUTRAL_BASELINE_REQUIRED")
    evidence = []
    active = set()

    def probe(atom):
        scene, run_id = yield atom
        active.symmetric_difference_update({atom})
        if any(scene[a] != (a in active) for a in candidates):
            raise ValueError("EXPLORATION_NOT_REVERSIBLE")
        evidence.append(dict(run_id=run_id, capability_id=atom, goal_observed=scene[target]))
        return scene[target]

    for length in (1, 2):
        options = tuple(permutations(candidates, length))
        outcomes = {}
        prefix = ()
        while (seq := _experiment_order(options, outcomes)):
            if prefix and prefix != seq[:-1]:
                if (yield from probe(prefix[0])):
                    raise ValueError("EXPLORATION_RESET_FAILED")
                prefix = ()
            for i, atom in enumerate(seq[len(prefix):], start=len(prefix)):
                found = yield from probe(atom)
                if found and i != length - 1:
                    raise ValueError("EXPLORATION_INCONSISTENT_PREFIX")
            prefix = () if found else seq[:-1]
            for atom in reversed(seq[len(prefix):]):
                if (yield from probe(atom)):
                    raise ValueError("EXPLORATION_RESET_FAILED")
            if found:
                quiet, _ = yield None
                if quiet != baseline:
                    raise ValueError("EXPLORATION_AMBIENT_CHANGE")
                for i, atom in enumerate(seq):
                    if (yield from probe(atom)) != (i == length - 1):
                        raise ValueError("EXPLORATION_REPEAT_FAILED")
                return dict(sequence=seq, evidence=evidence, target=target)
            outcomes[seq] = False
    raise ValueError("EXPLORATION_NO_REPRODUCIBLE_SEQUENCE")

def _attach_goal_observation(project, lineage, goal, target):
    """Copy only the pinned primary-window observer for this goal, never source actions."""
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Edge
    from automation_studio.learned_capability_dependency_closure import (
        build_learned_capability_dependency_closure, verify_materialized_dependency_closure,
    )

    if not lineage.get("source_blueprint_path"):
        return {}  # host-provided scene port
    source = Path(lineage["source_blueprint_path"])
    closure = build_learned_capability_dependency_closure(source)
    if closure["root_blueprint_sha256"] != lineage["source_identity"]["sha256"]:
        raise ValueError("EXPLORATION_OBSERVER_CHANGED")
    original = BlueprintV2Project.from_dict(json.loads(source.read_bytes()))
    candidates = [(node, observer) for node in original.nodes
                  if node.enabled and node.spec == "orchestrator.scene_state_source"
                  for observer in node.params.get("perception_profile", {}).get("observers", [])
                  if observer["output"]["scene_path"] == goal]
    if len(candidates) != 1:
        raise ValueError("EXPLORATION_SINGLE_INLINE_OBSERVER_REQUIRED")
    scene, observer = candidates[0]
    resources = {r.id: r for r in original.resources}
    bindings = [edge for edge in original.edges if edge.enabled and edge.kind == "resource"
                and edge.dst_node == scene.id]
    if sorted(e.dst_port for e in bindings) != ["capture_source", "capture_transport"]:
        raise ValueError("EXPLORATION_CAPTURE_BINDINGS_REQUIRED")
    views = [n for n in project.nodes if n.spec == "orchestrator.scene_state_source"]
    for edge in bindings:
        node = original.node_map()[edge.src_node]
        resource = resources[node.params["resource_id"]]
        if edge.dst_port == "capture_source" and (
                resource.value.get("source_kind") != "window_client" or resource.value.get("target_role") != "primary"):
            raise ValueError("EXPLORATION_PRIMARY_WINDOW_REQUIRED")
        project.resources.append(resource)
        project.nodes.append(node)
        for view in views:
            project.edges.append(BlueprintV2Edge(view.id + "_" + edge.dst_port, "resource",
                                                 node.id, edge.src_port, view.id, edge.dst_port))
    for view in views:
        view.params["perception_profile"] = dict(scene.params["perception_profile"], observers=[observer])
    assets = {}
    template = observer["params"].get("template_resource_id")
    if template:
        resource = resources[template]
        locator = resource.value["path"]
        if not any(d["kind"] == "template_image" and d["declared_locator"] == locator for d in closure["dependencies"]):
            raise ValueError("EXPLORATION_TEMPLATE_DEPENDENCY_REQUIRED")
        relative = f"observations/{target.stem}/{Path(locator).name}"
        assets[relative] = (source.parent / locator).read_bytes()
        resource.value["path"] = relative
        project.resources.append(resource)
    verify_materialized_dependency_closure(source, closure)
    return assets


def _switch_blueprint(discovery, target, repository):
    """Inline only self-contained reviewed press atoms. Never flatten arbitrary programs."""
    from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Edge, BlueprintV2Node, Position
    from automation_studio.learned_capability_composition import prepare_composed_blueprint
    from automation_studio.input_backend_registry import default_input_backend_descriptor_registry

    sequence = discovery["sequence"]
    rows = discovery["choices"]
    goal = discovery["target"]
    preview, assets = prepare_composed_blueprint(
        target, [(cid, rows[cid]["revision"]) for cid in sequence],
        "待复核的交互顺序", repository, step_parameters=[{} for _ in sequence],
    )
    if not preview["ok"] or len(assets) != len(sequence):
        raise ValueError("EXPLORATION_SELF_CONTAINED_ATOMS_REQUIRED")
    first = rows[sequence[0]]
    project = BlueprintV2Project("可逆交互 · " + goal, "before_1",
                                 settings={"real_input": False, "dry_run": True, "run_timeout_ms": 15000})
    from automation_studio.blueprint_v2.models import BlueprintV2Resource
    from automation_studio.supervised_desktop_io import SupervisedDesktopIOPolicy, SUPERVISED_DESKTOP_REAL_MODE
    policy = SupervisedDesktopIOPolicy("sequence.policy", SUPERVISED_DESKTOP_REAL_MODE,
        "virtual_desktop", ("key_press",), ("window_client",), max_actions=len(sequence),
        max_action_burst=len(sequence), max_total_duration_ms=15000)
    previous = None

    def edge(kind, src, port, dst, input_name):
        project.edges.append(BlueprintV2Edge("link_" + str(len(project.edges)), kind, src, port, dst, input_name))

    def add(name, spec, **params):
        nonlocal previous
        project.nodes.append(BlueprintV2Node(name, spec, params=params,
            position=Position(280.0 * len(project.nodes), 0.0)))
        if previous:
            edge("exec", *previous, name, "exec_in")
        previous = (name, "success")

    for i, (cid, data) in enumerate(zip(sequence, assets.values()), 1):
        child = BlueprintV2Project.from_dict(json.loads(data))
        key = child.node_map()[child.entry_node]
        transports = [r.value for r in child.resources if r.resource_type == "output_transport"]
        if (len(transports) != 1 or default_input_backend_descriptor_registry().require(
                transports[0]["backend_id"]).actuation_target_scope != "exact_window"
                or any(not n.enabled for n in child.nodes) or any(not e.enabled for e in child.edges)
                or key.spec != "input.key_press" or key.params["key"] != rows[cid]["key"]
                or child.watchers or child.subblueprint_instances
                or any(n != key and not n.spec.startswith("resource.") for n in child.nodes)
                or any(e.kind != "resource" or e.dst_node != key.id for e in child.edges)):
            raise ValueError("EXPLORATION_EXACT_PRESS_REQUIRED")
        if i == 1:
            project.resources = child.resources
            project.nodes.extend(n for n in child.nodes if n != key)
        elif child.resources != project.resources:
            raise ValueError("EXPLORATION_OUTPUT_MISMATCH")
        before, press = f"before_{i}", f"press_{i}"
        add(before, "orchestrator.scene_state_source", required_fresh=True)
        add("idle_" + str(i), "logic.scene_state_path_condition", path=goal, operator="==", expected=False)
        edge("data", before, "scene_state", previous[0], "scene_state")
        edge("exec", previous[0], "false", "blocked", "exec_in")
        previous = (previous[0], "true")
        add(press, key.spec, **key.params)
        edge("resource", "limit", "supervised_desktop_io_policy", press, "supervised_desktop_io_policy")
        for e in child.edges:
            edge("resource", e.src_node, e.src_port, press, e.dst_port)

    add("effect", "perception.verify_action_effect", effect_kind="scene_path_equals",
        scene_path=goal, expected_value=True, timeout_ms=1200, require_same_generation=True)
    edge("data", before, "scene_state", "effect", "scene_state")
    edge("data", press, "action_receipt", "effect", "action_receipt")
    edge("exec", "effect", "timeout", "blocked", "exec_in")
    project.resources.append(BlueprintV2Resource("limit", "supervised_desktop_io_policy", value=policy.to_dict()))
    project.nodes.append(BlueprintV2Node("limit", "resource.supervised_desktop_io_policy", params={"resource_id": "limit"}, position=Position(520, -340)))
    add("done", "core.log", message="已验证目标变化")
    project.nodes.append(BlueprintV2Node("blocked", "core.fail", params={"reason": "INTERACTION_EFFECT_NOT_ESTABLISHED"}, position=Position(1680, 360)))
    predicate = dict(scene_path=goal, operator="eq", expected=True)
    meta = dict(intent_family=first["intent"], intent_signature={"goal": goal},
                preconditions=[], side_effect_policy="SEND_INPUT",
                applicability=dict(environment_contract_id=first["environment"], learning_scope_id=first["scope"],
                                   allowed_side_effect_policies=["SEND_INPUT"], composition_family="verified_key_sequence"),
                verification=dict(**predicate, require_fresh=True, settle_seconds=0.0),
                effect_signature=dict(kind="verified_scene_state_transition", **predicate),
                source_atoms=[rows[cid]["ref"] for cid in sequence],
                replaces=discovery["replaces"], rejected_run=discovery["rejected_run"])
    return project, meta


def _export_interaction(p, metadata, capability_id, terminal, title, target):
    from automation_studio.blueprint_v2.models import BlueprintInterfaceDefinition, BlueprintInterfacePort, BlueprintInterfaceBinding, ProjectCapabilityExport
    from automation_studio.project_capability_composition import canonical_port_contracts
    from automation_studio.blueprint_live_patch import preview_new_blueprint

    revision = sha256(_canonical_json(p.to_dict()).encode()).hexdigest()
    interface = BlueprintInterfaceDefinition(
        interface_id="interface." + capability_id,
        definition_document_id="definition." + capability_id,
        revision_or_hash=revision,
        ports=[
            BlueprintInterfacePort("start", "Start", "input", "exec", "exec", required=True),
            BlueprintInterfacePort("completed", "Completed", "output", "exec", "exec"),
        ],
        bindings=[
            BlueprintInterfaceBinding("start", p.entry_node, "exec_in"),
            BlueprintInterfaceBinding("completed", terminal, "success"),
        ],
    )
    p.blueprint_interface = interface
    p.project_capability_exports = [
        ProjectCapabilityExport(
            capability_id,
            interface.interface_id,
            revision,
            revision,
            port_contracts=canonical_port_contracts(interface),
            display_name=title,
            metadata=metadata,
        )
    ]
    preview = preview_new_blueprint(p.to_dict(), source_path=target)
    if not preview["ok"]:
        raise ValueError(preview["issues"])
    return preview, revision, interface
