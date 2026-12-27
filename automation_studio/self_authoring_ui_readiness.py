from __future__ import annotations

"""Read-only UI readiness projection for the sealed self-authoring product path.

This module deliberately owns no authoring or runtime authority.  It projects the
currently active Blueprint v2 document into a bounded checklist that tells the Qt
workbench whether the document is suitable to become the explicit environment
seed for the already-sealed Goal Admission -> Capability Discovery -> Blueprint
Draft -> normal product-run flow.

It never mutates a Blueprint, generates a RuntimePlan for execution, creates a
Runner, resolves a live input target, calls a model provider, promotes a behavior,
or writes learning/strategy memory.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.blueprint_draft_authoring import BlueprintDraftAuthoringError, load_blueprint_draft_seed
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.natural_language_goal_adapter import (
    validate_goal_adapter_profile_for_authoring,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.self_authoring_behavior import (
    SelfAuthoringBehaviorError,
    SelfAuthoringEnvironmentContract,
)

SELF_AUTHORING_UI_READINESS_SCHEMA = "self_authoring_ui_readiness_v0_1"
SELF_AUTHORING_UI_READINESS_CONTRACT = (
    "active_blueprint_readonly_projection_standard_validation_compile_environment_contract_"
    "goal_adapter_profile_capability_catalog_no_model_call_no_blueprint_mutation_no_runtime_"
    "authority_no_input_no_promotion_no_memory_write_v0_1"
)


@dataclass(frozen=True, slots=True)
class SelfAuthoringUiCheck:
    check_id: str
    ok: bool
    label: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "ok": bool(self.ok),
            "label": self.label,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class SelfAuthoringUiReadiness:
    project_name: str
    project_path: str
    dirty: bool
    checks: tuple[SelfAuthoringUiCheck, ...]
    capability_catalog_revision: str = ""
    capability_descriptor_count: int = 0
    environment_contract_id: str = ""
    goal_adapter_profile_id: str = ""
    goal_adapter_mode: str = ""
    allowed_locales: tuple[str, ...] = field(default_factory=tuple)
    stable_saved_seed: bool = False
    required_resource_types: tuple[str, ...] = field(default_factory=tuple)
    missing_resource_types: tuple[str, ...] = field(default_factory=tuple)
    selected_action_spec_id: str = ""
    selected_action_runtime_op: str = ""
    issues: tuple[str, ...] = field(default_factory=tuple)
    schema: str = SELF_AUTHORING_UI_READINESS_SCHEMA
    contract: str = SELF_AUTHORING_UI_READINESS_CONTRACT

    @property
    def ready(self) -> bool:
        return bool(self.checks) and all(item.ok for item in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "project_name": self.project_name,
            "project_path": self.project_path,
            "dirty": bool(self.dirty),
            "ready": self.ready,
            "checks": [item.to_dict() for item in self.checks],
            "capability_catalog_revision": self.capability_catalog_revision,
            "capability_descriptor_count": int(self.capability_descriptor_count),
            "environment_contract_id": self.environment_contract_id,
            "goal_adapter_profile_id": self.goal_adapter_profile_id,
            "goal_adapter_mode": self.goal_adapter_mode,
            "allowed_locales": list(self.allowed_locales),
            "stable_saved_seed": bool(self.stable_saved_seed),
            "required_resource_types": list(self.required_resource_types),
            "missing_resource_types": list(self.missing_resource_types),
            "selected_action_spec_id": self.selected_action_spec_id,
            "selected_action_runtime_op": self.selected_action_runtime_op,
            "issues": list(self.issues),
            "authority": {
                "model_called": False,
                "blueprint_mutated": False,
                "runtime_plan_execution_authority": False,
                "runner_created": False,
                "input_authority": False,
                "promotion_performed": False,
                "behavior_learning_write": False,
                "strategy_memory_write": False,
            },
        }


def _check(check_id: str, ok: bool, label: str, detail: str = "") -> SelfAuthoringUiCheck:
    return SelfAuthoringUiCheck(check_id, bool(ok), label, str(detail or ""))


def _resource_count(project: BlueprintV2Project, resource_type: str) -> int:
    return sum(
        1
        for item in list(getattr(project, "resources", []) or [])
        if str(getattr(item, "resource_type", "") or "") == resource_type
    )


def _resource_ids(project: BlueprintV2Project, resource_type: str) -> tuple[str, ...]:
    return tuple(
        str(getattr(item, "id", "") or "")
        for item in list(getattr(project, "resources", []) or [])
        if str(getattr(item, "resource_type", "") or "") == resource_type
    )


def _resource_provider_nodes(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    resource_type: str,
) -> tuple[str, ...]:
    resource_ids = set(_resource_ids(project, resource_type))
    providers: list[str] = []
    for node in list(getattr(project, "nodes", []) or []):
        if not bool(getattr(node, "enabled", True)):
            continue
        try:
            spec = registry.get(str(getattr(node, "spec", "") or ""))
        except Exception:
            continue
        if "resource_node" not in set(spec.capabilities):
            continue
        if not any(port.layer == "resource" and port.port_type == resource_type for port in spec.outputs):
            continue
        resource_id = str(dict(getattr(node, "params", {}) or {}).get("resource_id", "") or "")
        if resource_id and resource_id in resource_ids:
            providers.append(str(getattr(node, "id", "") or ""))
    return tuple(providers)


def _selected_action_preflight(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    environment: SelfAuthoringEnvironmentContract | None,
) -> tuple[str, str, tuple[str, ...], str]:
    if environment is None:
        return "", "", (), "blocked by Environment Contract"
    policies = [
        item
        for item in list(getattr(project, "resources", []) or [])
        if str(getattr(item, "resource_type", "") or "") == "supervised_desktop_io_policy"
    ]
    if len(policies) != 1:
        return "", "", (), f"requires exactly one supervised_desktop_io_policy, found {len(policies)}"
    allowed_actions = {
        str(item or "").strip()
        for item in list(dict(getattr(policies[0], "value", {}) or {}).get("allowed_actions", []) or [])
        if str(item or "").strip()
    }
    required_tags = set(environment.action_affordance.required_tags)
    candidates = []
    for spec in registry.all():
        runtime = getattr(spec, "runtime", None)
        runtime_op = str(getattr(runtime, "op", "") or "") if runtime is not None else ""
        if not runtime_op or runtime_op not in allowed_actions:
            continue
        if not required_tags.issubset(set(spec.capabilities)):
            continue
        declared_params = {item.name for item in spec.params}
        bound_names = {name for name, _source in environment.action_affordance.goal_parameter_bindings}
        bound_names.update(name for name, _value in environment.action_affordance.literal_params)
        if not bound_names.issubset(declared_params):
            continue
        candidates.append(spec)
    if len(candidates) != 1:
        detail = (
            "no action capability satisfies required tags + supervised policy"
            if not candidates
            else "ambiguous action capabilities: " + ",".join(item.spec_id for item in candidates)
        )
        return "", "", (), detail
    spec = candidates[0]
    resource_inputs = tuple(
        sorted({port.port_type for port in spec.inputs if port.layer == "resource"})
    )
    return spec.spec_id, str(spec.runtime.op or ""), resource_inputs, f"{spec.spec_id} -> {spec.runtime.op}"


def goal_adapter_profiles(project: BlueprintV2Project) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    for node in list(getattr(project, "nodes", []) or []):
        if not bool(getattr(node, "enabled", True)):
            continue
        if str(getattr(node, "spec", "") or "") != "resource.goal_adapter_profile":
            continue
        profiles.append(dict(getattr(node, "params", {}) or {}))
    return profiles


def single_goal_adapter_profile(project: BlueprintV2Project) -> dict[str, Any]:
    """Return the exact single saved Goal Adapter Profile or fail closed."""

    profiles = goal_adapter_profiles(project)
    if len(profiles) != 1:
        raise ValueError(f"SELF_AUTHORING_UI_GOAL_ADAPTER_PROFILE_COUNT_INVALID:{len(profiles)}")
    profile = dict(profiles[0])
    issues = validate_goal_adapter_profile_for_authoring(profile)
    if issues:
        raise ValueError("SELF_AUTHORING_UI_GOAL_ADAPTER_PROFILE_INVALID:" + ";".join(issues[:12]))
    return profile


def inspect_self_authoring_ui_readiness(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    project_path: str | Path | None = None,
    dirty: bool = False,
) -> SelfAuthoringUiReadiness:
    """Build one detached read-only readiness snapshot for the active document."""

    source_path = Path(project_path).expanduser().resolve(strict=False) if project_path else None
    checks: list[SelfAuthoringUiCheck] = []
    issues: list[str] = []
    environment_contract_id = ""
    profile_id = ""
    profile_mode = ""
    allowed_locales: tuple[str, ...] = ()
    environment: SelfAuthoringEnvironmentContract | None = None
    selected_action_spec_id = ""
    selected_action_runtime_op = ""
    required_resource_types: tuple[str, ...] = ()
    missing_resource_types: tuple[str, ...] = ()

    stable_saved_seed = bool(source_path is not None and source_path.exists() and source_path.is_file() and not dirty)
    checks.append(
        _check(
            "stable_saved_environment_seed",
            stable_saved_seed,
            "Saved Environment Seed",
            (f"path={source_path}" if source_path is not None else "project has no saved path")
            + ("; document is dirty" if dirty else ""),
        )
    )

    validation = validate_blueprint_v2(project, registry, source_path=source_path)
    checks.append(
        _check(
            "standard_validation",
            validation.ok,
            "Standard Validator",
            "PASS" if validation.ok else "; ".join(str(item) for item in validation.errors[:6]),
        )
    )
    if not validation.ok:
        issues.extend(str(item) for item in validation.errors[:12])

    compile_ok = False
    compile_detail = ""
    if validation.ok:
        try:
            plan = compile_blueprint_v2_to_runtime_plan(
                project,
                registry,
                source_path=source_path,
            )
            compile_ok = str(plan.meta.get("compiler", "") or "") == "blueprint_v2_to_runtime_plan"
            compile_detail = (
                f"nodes={len(plan.nodes)} edges={len(plan.edges)}"
                if compile_ok
                else "standard compiler provenance missing"
            )
        except Exception as exc:  # readiness projection must report, never mutate/recover.
            compile_detail = f"{type(exc).__name__}: {exc}"
            issues.append(compile_detail)
    else:
        compile_detail = "blocked by Standard Validator"
    checks.append(_check("standard_compile", compile_ok, "Standard Compiler", compile_detail))

    seed_shape_ok = False
    seed_shape_detail = "blocked by saved/clean Standard Validator"
    if stable_saved_seed and validation.ok:
        try:
            seed_snapshot = load_blueprint_draft_seed(source_path, registry)
            seed_shape_ok = True
            seed_shape_detail = (
                f"entry={seed_snapshot.entry_node_id} "
                f"resource_providers={len(seed_snapshot.resource_providers)}"
            )
        except BlueprintDraftAuthoringError as exc:
            seed_shape_detail = f"{exc.code}: {exc.detail}"
            issues.append(seed_shape_detail)
        except Exception as exc:
            seed_shape_detail = f"{type(exc).__name__}: {exc}"
            issues.append(seed_shape_detail)
    checks.append(
        _check(
            "resource_only_environment_seed_shape",
            seed_shape_ok,
            "Resource-only Environment Seed Shape",
            seed_shape_detail,
        )
    )

    try:
        environment = SelfAuthoringEnvironmentContract.from_seed_project(project)
        environment_contract_id = environment.contract_id
        environment_ok = True
        environment_detail = f"contract={environment.contract_id} family={environment.composition_family}"
    except SelfAuthoringBehaviorError as exc:
        environment_ok = False
        environment_detail = f"{exc.code}: {exc.detail}"
        issues.append(environment_detail)
    checks.append(
        _check(
            "self_authoring_environment_contract",
            environment_ok,
            "Self-Authoring Environment Contract",
            environment_detail,
        )
    )

    meta = dict(getattr(project, "meta", {}) or {})
    seed_only = meta.get("self_authoring_environment_seed_only") is True
    contains_goal_behavior = meta.get("contains_goal_behavior") is False
    checks.append(
        _check(
            "explicit_environment_seed_boundary",
            seed_only and contains_goal_behavior,
            "Explicit Environment Seed Boundary",
            (
                f"seed_only={meta.get('self_authoring_environment_seed_only')!r} "
                f"contains_goal_behavior={meta.get('contains_goal_behavior')!r}"
            ),
        )
    )

    window_binding_count = _resource_count(project, "window_binding")
    checks.append(
        _check(
            "single_window_binding_resource",
            window_binding_count == 1,
            "Window Binding Resource",
            f"count={window_binding_count}; expected exactly 1",
        )
    )
    input_policy_count = _resource_count(project, "supervised_desktop_io_policy")
    checks.append(
        _check(
            "single_supervised_input_policy_resource",
            input_policy_count == 1,
            "Supervised Input Policy Resource",
            f"count={input_policy_count}; expected exactly 1",
        )
    )

    selected_action_spec_id, selected_action_runtime_op, action_resource_inputs, action_detail = _selected_action_preflight(
        project, registry, environment
    )
    action_ok = bool(selected_action_spec_id and selected_action_runtime_op)
    checks.append(
        _check(
            "action_capability_preflight",
            action_ok,
            "Action Capability Preflight",
            action_detail,
        )
    )

    # The generated verified-side-effect scaffold always contains a fresh
    # SceneState observation.  The standard compiler requires an explicit
    # CaptureTransport for that scene node; treating only capture_source as
    # sufficient makes an otherwise READY blank-seed workflow author a
    # Blueprint that cannot enter the canonical product path.
    base_required = {
        "window_binding",
        "capture_source",
        "capture_transport",
        "observer_profile",
        "supervised_desktop_io_policy",
    }
    base_required.update(action_resource_inputs)
    required_resource_types = tuple(sorted(base_required))
    missing: list[str] = []
    stack_details: list[str] = []
    for resource_type in required_resource_types:
        count = _resource_count(project, resource_type)
        providers = _resource_provider_nodes(project, registry, resource_type)
        ok = count == 1 and len(providers) == 1
        stack_details.append(
            f"{resource_type}: resources={count}, provider_nodes={len(providers)}"
        )
        if not ok:
            missing.append(resource_type)
    missing_resource_types = tuple(missing)
    stack_ok = bool(required_resource_types) and not missing_resource_types
    checks.append(
        _check(
            "canonical_environment_resource_stack",
            stack_ok,
            "Canonical Environment Resource Stack",
            "; ".join(stack_details) if stack_details else "blocked by action/environment preflight",
        )
    )

    profiles = goal_adapter_profiles(project)
    profile_ok = False
    profile_detail = f"count={len(profiles)}; expected exactly 1"
    if len(profiles) == 1:
        profile = profiles[0]
        profile_id = str(profile.get("profile_id", "") or "")
        profile_mode = str(profile.get("adapter_mode", "") or "")
        allowed_locales = tuple(str(item or "").strip() for item in list(profile.get("allowed_locales", []) or []) if str(item or "").strip())
        profile_issues = validate_goal_adapter_profile_for_authoring(profile)
        profile_ok = not profile_issues
        profile_detail = (
            f"profile={profile_id or '-'}"
            if profile_ok
            else "; ".join(profile_issues[:6])
        )
        issues.extend(profile_issues[:12])
    checks.append(
        _check(
            "single_valid_goal_adapter_profile",
            profile_ok,
            "Goal Adapter Profile",
            profile_detail,
        )
    )

    catalog_revision = ""
    descriptor_count = 0
    catalog_ok = False
    catalog_detail = ""
    try:
        catalog = build_capability_catalog_snapshot(registry)
        catalog_revision = catalog.catalog_revision
        descriptor_count = len(catalog.descriptors)
        catalog_ok = descriptor_count > 0 and bool(catalog_revision)
        catalog_detail = f"descriptors={descriptor_count} revision={catalog_revision}"
    except Exception as exc:
        catalog_detail = f"{type(exc).__name__}: {exc}"
        issues.append(catalog_detail)
    checks.append(
        _check(
            "capability_catalog_available",
            catalog_ok,
            "Capability Discovery Catalog",
            catalog_detail,
        )
    )

    return SelfAuthoringUiReadiness(
        project_name=str(getattr(project, "name", "") or "未命名蓝图"),
        project_path=str(source_path) if source_path is not None else "",
        dirty=bool(dirty),
        checks=tuple(checks),
        capability_catalog_revision=catalog_revision,
        capability_descriptor_count=descriptor_count,
        environment_contract_id=environment_contract_id,
        goal_adapter_profile_id=profile_id,
        goal_adapter_mode=profile_mode,
        allowed_locales=allowed_locales,
        stable_saved_seed=stable_saved_seed,
        required_resource_types=required_resource_types,
        missing_resource_types=missing_resource_types,
        selected_action_spec_id=selected_action_spec_id,
        selected_action_runtime_op=selected_action_runtime_op,
        issues=tuple(dict.fromkeys(issues)),
    )


__all__ = [
    "SELF_AUTHORING_UI_READINESS_SCHEMA",
    "SELF_AUTHORING_UI_READINESS_CONTRACT",
    "SelfAuthoringUiCheck",
    "SelfAuthoringUiReadiness",
    "goal_adapter_profiles",
    "single_goal_adapter_profile",
    "inspect_self_authoring_ui_readiness",
]
