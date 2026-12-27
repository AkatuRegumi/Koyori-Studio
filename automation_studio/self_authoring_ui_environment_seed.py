from __future__ import annotations

"""Authoring-only product bridge for preparing a normal Blueprint as a Self-Authoring Environment Seed.

Phase 14C closes the normal-UI setup gap without inventing a second workflow model.
The service accepts one explicit typed environment-contract request, validates it
through the already-sealed ``SelfAuthoringEnvironmentContract`` types, and
returns a detached normal ``BlueprintV2Project`` candidate.  The caller may then
commit that candidate through the ordinary document/undo/save path.

It never saves files, calls a model provider, compiles for execution, creates a
Runner, resolves live HWND/PID/coordinates, dispatches input, promotes behavior,
or writes learning/strategy memory.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Iterable

from automation_studio.blueprint_v2.models import BlueprintV2Node, BlueprintV2Project, Position
from automation_studio.self_authoring_behavior import (
    SELF_AUTHORING_ENVIRONMENT_SCHEMA,
    SelfAuthoringActionAffordance,
    SelfAuthoringBehaviorError,
    SelfAuthoringEnvironmentContract,
    SelfAuthoringVerificationContract,
)

SELF_AUTHORING_UI_ENVIRONMENT_SEED_REQUEST_SCHEMA = "self_authoring_ui_environment_seed_request_v0_1"
SELF_AUTHORING_UI_ENVIRONMENT_SEED_RESULT_SCHEMA = "self_authoring_ui_environment_seed_result_v0_1"
SELF_AUTHORING_UI_ENVIRONMENT_SEED_CONTRACT = (
    "explicit_ui_environment_contract_to_detached_normal_blueprintv2_seed_candidate_"
    "resource_only_shape_single_core_start_no_file_save_no_model_no_runtimeplan_execution_"
    "no_runner_no_input_no_promotion_no_learning_or_strategy_memory_write_v0_1"
)


class SelfAuthoringUiEnvironmentSeedError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "SELF_AUTHORING_UI_ENVIRONMENT_SEED_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _stable_tuple(values: Iterable[Any]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        token = _stable_text(raw)
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return tuple(result)


def _unique_node_id(project: BlueprintV2Project, base: str) -> str:
    existing = {str(item.id) for item in list(project.nodes or [])}
    if base not in existing:
        return base
    index = 2
    while f"{base}_{index}" in existing:
        index += 1
    return f"{base}_{index}"


def _resource_only_seed_shape(project: BlueprintV2Project) -> tuple[bool, str]:
    if list(getattr(project, "subblueprint_instances", []) or []):
        return False, "SubBlueprint instances are not allowed in an Environment Seed"
    if list(getattr(project, "project_capability_imports", []) or []):
        return False, "ProjectCapability imports are not allowed in an Environment Seed"
    if list(getattr(project, "edges", []) or []):
        return False, "Environment Seed may not contain behavior/resource edges"

    starts = [node for node in list(project.nodes or []) if str(node.spec or "") == "core.start"]
    if len(starts) > 1:
        return False, f"Environment Seed may contain at most one core.start before initialization, found {len(starts)}"

    for node in list(project.nodes or []):
        spec_id = str(node.spec or "")
        if spec_id == "core.start":
            continue
        if not spec_id.startswith("resource."):
            return False, f"non-resource behavior node is present: {node.id} ({spec_id})"
    return True, "resource-only seed shape"


@dataclass(frozen=True, slots=True)
class SelfAuthoringUiEnvironmentSeedRequest:
    contract_id: str
    allowed_goal_intents: tuple[str, ...]
    allowed_side_effect_policies: tuple[str, ...]
    action_required_tags: tuple[str, ...]
    action_goal_parameter_bindings: tuple[tuple[str, str], ...]
    action_literal_params: tuple[tuple[str, Any], ...] = field(default_factory=tuple)
    verification_scene_path: str = ""
    verification_operator: str = "=="
    verification_expected: Any = None
    verification_require_fresh: bool = True
    verification_settle_seconds: float = 0.25
    success_message: str = "SELF_AUTHORED_GOAL_VERIFIED"
    failure_reason: str = "SELF_AUTHORED_POSTCONDITION_FAILED"
    composition_family: str = "verified_atomic_side_effect"
    schema: str = SELF_AUTHORING_UI_ENVIRONMENT_SEED_REQUEST_SCHEMA
    contract: str = SELF_AUTHORING_UI_ENVIRONMENT_SEED_CONTRACT

    def __post_init__(self) -> None:
        if not _stable_text(self.contract_id):
            raise SelfAuthoringUiEnvironmentSeedError("SELF_AUTHORING_UI_ENVIRONMENT_CONTRACT_ID_EMPTY")
        if not _stable_tuple(self.allowed_goal_intents):
            raise SelfAuthoringUiEnvironmentSeedError("SELF_AUTHORING_UI_ENVIRONMENT_ALLOWED_INTENTS_EMPTY")
        if not _stable_tuple(self.allowed_side_effect_policies):
            raise SelfAuthoringUiEnvironmentSeedError("SELF_AUTHORING_UI_ENVIRONMENT_SIDE_EFFECTS_EMPTY")
        if not _stable_tuple(self.action_required_tags):
            raise SelfAuthoringUiEnvironmentSeedError("SELF_AUTHORING_UI_ENVIRONMENT_ACTION_TAGS_EMPTY")
        if not _stable_text(self.verification_scene_path):
            raise SelfAuthoringUiEnvironmentSeedError("SELF_AUTHORING_UI_ENVIRONMENT_VERIFICATION_PATH_EMPTY")

    def environment_contract(self) -> SelfAuthoringEnvironmentContract:
        try:
            return SelfAuthoringEnvironmentContract(
                contract_id=_stable_text(self.contract_id),
                composition_family=_stable_text(self.composition_family),
                allowed_goal_intents=_stable_tuple(self.allowed_goal_intents),
                allowed_side_effect_policies=_stable_tuple(self.allowed_side_effect_policies),
                action_affordance=SelfAuthoringActionAffordance(
                    required_tags=_stable_tuple(self.action_required_tags),
                    goal_parameter_bindings=tuple(
                        sorted(
                            (_stable_text(name), _stable_text(source))
                            for name, source in self.action_goal_parameter_bindings
                            if _stable_text(name) or _stable_text(source)
                        )
                    ),
                    literal_params=tuple(
                        sorted((str(name), deepcopy(value)) for name, value in self.action_literal_params)
                    ),
                ),
                verification=SelfAuthoringVerificationContract(
                    scene_path=_stable_text(self.verification_scene_path),
                    operator=_stable_text(self.verification_operator) or "==",
                    expected=deepcopy(self.verification_expected),
                    require_fresh=bool(self.verification_require_fresh),
                    settle_seconds=float(self.verification_settle_seconds),
                ),
                success_message=_stable_text(self.success_message) or "SELF_AUTHORED_GOAL_VERIFIED",
                failure_reason=_stable_text(self.failure_reason) or "SELF_AUTHORED_POSTCONDITION_FAILED",
                schema=SELF_AUTHORING_ENVIRONMENT_SCHEMA,
            )
        except SelfAuthoringBehaviorError as exc:
            raise SelfAuthoringUiEnvironmentSeedError(exc.code, exc.detail) from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "contract_id": self.contract_id,
            "composition_family": self.composition_family,
            "allowed_goal_intents": list(self.allowed_goal_intents),
            "allowed_side_effect_policies": list(self.allowed_side_effect_policies),
            "action_required_tags": list(self.action_required_tags),
            "action_goal_parameter_bindings": {
                name: source for name, source in self.action_goal_parameter_bindings
            },
            "action_literal_params": {
                name: deepcopy(value) for name, value in self.action_literal_params
            },
            "verification": {
                "scene_path": self.verification_scene_path,
                "operator": self.verification_operator,
                "expected": deepcopy(self.verification_expected),
                "require_fresh": bool(self.verification_require_fresh),
                "settle_seconds": float(self.verification_settle_seconds),
            },
            "success_message": self.success_message,
            "failure_reason": self.failure_reason,
            "authority": {
                "blueprint_candidate_only": True,
                "file_save": False,
                "model_called": False,
                "runtime_plan_execution": False,
                "runner_created": False,
                "input_authority": False,
                "promotion_performed": False,
                "behavior_learning_write": False,
                "strategy_memory_write": False,
            },
        }


@dataclass(slots=True)
class SelfAuthoringUiEnvironmentSeedResult:
    project: BlueprintV2Project
    environment_contract: SelfAuthoringEnvironmentContract
    entry_node_id: str
    entry_node_created: bool
    schema: str = SELF_AUTHORING_UI_ENVIRONMENT_SEED_RESULT_SCHEMA
    contract: str = SELF_AUTHORING_UI_ENVIRONMENT_SEED_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "environment_contract": self.environment_contract.to_dict(),
            "entry_node_id": self.entry_node_id,
            "entry_node_created": bool(self.entry_node_created),
            "normal_blueprint_v2_project": True,
            "seed_only": True,
            "contains_goal_behavior": False,
            "authority": {
                "blueprint_candidate_only": True,
                "file_save": False,
                "model_called": False,
                "runtime_plan_execution": False,
                "runner_created": False,
                "input_authority": False,
                "promotion_performed": False,
                "behavior_learning_write": False,
                "strategy_memory_write": False,
            },
        }


def prepare_self_authoring_environment_seed(
    project: BlueprintV2Project,
    request: SelfAuthoringUiEnvironmentSeedRequest,
) -> SelfAuthoringUiEnvironmentSeedResult:
    """Return one detached resource-only Environment Seed candidate.

    Existing resource records/resource nodes are preserved.  The function may
    create exactly one ``core.start`` anchor when none exists.  Any behavior
    graph, executable node, SubBlueprint instance/import, or edge fails closed.
    """

    candidate = deepcopy(project)
    shape_ok, detail = _resource_only_seed_shape(candidate)
    if not shape_ok:
        raise SelfAuthoringUiEnvironmentSeedError(
            "SELF_AUTHORING_UI_ENVIRONMENT_SEED_SHAPE_INVALID",
            detail,
        )

    environment = request.environment_contract()
    starts = [node for node in list(candidate.nodes or []) if str(node.spec or "") == "core.start"]
    entry_created = False
    if not starts:
        node_id = _unique_node_id(candidate, "self_authoring_seed_start")
        candidate.nodes.append(
            BlueprintV2Node(
                id=node_id,
                spec="core.start",
                title="Environment Seed Start",
                position=Position(-900.0, 0.0),
                params={},
                note="Host/user-authored Environment Seed entry anchor",
            )
        )
        starts = [candidate.nodes[-1]]
        entry_created = True

    entry = starts[0]
    if candidate.entry_node and candidate.entry_node != entry.id:
        raise SelfAuthoringUiEnvironmentSeedError(
            "SELF_AUTHORING_UI_ENVIRONMENT_ENTRY_CONFLICT",
            f"existing entry_node={candidate.entry_node!r} is not the sole core.start {entry.id!r}",
        )
    candidate.entry_node = entry.id

    meta = dict(candidate.meta or {})
    meta["self_authoring_environment_contract"] = environment.to_dict()
    meta["self_authoring_environment_seed_only"] = True
    meta["contains_goal_behavior"] = False
    candidate.meta = meta

    return SelfAuthoringUiEnvironmentSeedResult(
        project=candidate,
        environment_contract=environment,
        entry_node_id=entry.id,
        entry_node_created=entry_created,
    )


__all__ = [
    "SELF_AUTHORING_UI_ENVIRONMENT_SEED_REQUEST_SCHEMA",
    "SELF_AUTHORING_UI_ENVIRONMENT_SEED_RESULT_SCHEMA",
    "SELF_AUTHORING_UI_ENVIRONMENT_SEED_CONTRACT",
    "SelfAuthoringUiEnvironmentSeedError",
    "SelfAuthoringUiEnvironmentSeedRequest",
    "SelfAuthoringUiEnvironmentSeedResult",
    "prepare_self_authoring_environment_seed",
]
