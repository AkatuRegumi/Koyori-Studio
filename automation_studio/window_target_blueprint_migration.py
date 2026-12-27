from __future__ import annotations

"""Explicit one-way migration from Blueprint-owned WindowBinding to product target roles.

WB6 keeps historical ``window_binding`` resources executable for compatibility, but
new product authoring must not create a second durable external-target truth inside a
Blueprint.  This module only rewrites explicitly selected saved Blueprint resources;
it never binds a real window, creates a Product Window Target profile, or talks to the
Runner/Capture/Input services.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.capture_source_registry import (
    CAPTURE_SOURCE_RESOURCE_TYPE,
    WINDOW_BINDING_RESOURCE_TYPE,
)
from automation_studio.external_bounded_input import INPUT_EXECUTION_POLICY_RESOURCE_TYPE


WINDOW_TARGET_BLUEPRINT_MIGRATION_SCHEMA = "window_target_blueprint_migration_v0_1"
WINDOW_TARGET_BLUEPRINT_MIGRATION_CONTRACT = (
    "explicit_one_way_legacy_blueprint_window_binding_to_product_target_role_v0_1"
)
WINDOW_TARGET_BLUEPRINT_MIGRATION_BLOCKED = "WINDOW_TARGET_BLUEPRINT_MIGRATION_BLOCKED"
WINDOW_TARGET_BLUEPRINT_MIGRATION_NOT_FOUND = "WINDOW_TARGET_BLUEPRINT_MIGRATION_NOT_FOUND"
WINDOW_TARGET_BLUEPRINT_MIGRATION_NO_CONSUMERS = "WINDOW_TARGET_BLUEPRINT_MIGRATION_NO_CONSUMERS"


class WindowTargetBlueprintMigrationError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(f"{self.code}: {self.detail}")


@dataclass(frozen=True)
class WindowTargetBlueprintMigrationPlan:
    binding_resource_id: str
    binding_id: str
    target_role: str
    capture_source_resource_ids: tuple[str, ...] = ()
    input_policy_resource_ids: tuple[str, ...] = ()
    blocking_references: tuple[str, ...] = ()
    removable_binding_resource: bool = False
    schema: str = WINDOW_TARGET_BLUEPRINT_MIGRATION_SCHEMA
    contract: str = WINDOW_TARGET_BLUEPRINT_MIGRATION_CONTRACT

    @property
    def can_apply(self) -> bool:
        return bool(
            not self.blocking_references
            and (self.capture_source_resource_ids or self.input_policy_resource_ids)
            and self.removable_binding_resource
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "binding_resource_id": self.binding_resource_id,
            "binding_id": self.binding_id,
            "target_role": self.target_role,
            "capture_source_resource_ids": list(self.capture_source_resource_ids),
            "input_policy_resource_ids": list(self.input_policy_resource_ids),
            "blocking_references": list(self.blocking_references),
            "removable_binding_resource": bool(self.removable_binding_resource),
            "can_apply": bool(self.can_apply),
            "direction": "legacy_blueprint_binding_to_product_target_role_only",
            "creates_product_target_profile": False,
            "binds_runtime_window": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
        }


@dataclass(frozen=True)
class WindowTargetBlueprintMigrationResult:
    project: BlueprintV2Project
    plan: WindowTargetBlueprintMigrationPlan
    removed_resource_ids: tuple[str, ...] = field(default_factory=tuple)


def _binding_aliases(resource: Any) -> tuple[str, ...]:
    value = dict(getattr(resource, "value", {}) or {})
    domain_id = str(value.get("binding_id", "") or "").strip()
    record_id = str(getattr(resource, "id", "") or "").strip()
    return tuple(dict.fromkeys(item for item in (record_id, domain_id) if item))


def analyze_legacy_window_binding_migration(
    project: BlueprintV2Project,
    *,
    binding_resource_id: str,
    target_role: str = "primary",
) -> WindowTargetBlueprintMigrationPlan:
    role = str(target_role or "").strip().lower()
    if role != "primary":
        raise WindowTargetBlueprintMigrationError(
            WINDOW_TARGET_BLUEPRINT_MIGRATION_BLOCKED,
            f"WB6 supports only product target_role='primary', got {target_role!r}",
        )
    resource_id = str(binding_resource_id or "").strip()
    binding = next(
        (
            item
            for item in project.resources
            if item.resource_type == WINDOW_BINDING_RESOURCE_TYPE and item.id == resource_id
        ),
        None,
    )
    if binding is None:
        raise WindowTargetBlueprintMigrationError(
            WINDOW_TARGET_BLUEPRINT_MIGRATION_NOT_FOUND,
            f"window_binding resource {resource_id!r} was not found",
        )
    aliases = set(_binding_aliases(binding))
    binding_id = str(dict(binding.value or {}).get("binding_id", binding.id) or binding.id).strip()
    capture_ids: list[str] = []
    input_ids: list[str] = []
    blockers: list[str] = []

    for resource in project.resources:
        if resource.id == binding.id:
            continue
        value = dict(resource.value or {})
        ref = str(value.get("window_binding_id", "") or "").strip()
        if not ref or ref not in aliases:
            continue
        if resource.resource_type == CAPTURE_SOURCE_RESOURCE_TYPE:
            existing_role = str(value.get("target_role", "") or "").strip()
            if existing_role:
                blockers.append(
                    f"resource:{resource.id}:capture_source already declares target_role={existing_role!r}"
                )
            else:
                capture_ids.append(resource.id)
        elif resource.resource_type == INPUT_EXECUTION_POLICY_RESOURCE_TYPE:
            existing_role = str(value.get("target_role", "") or "").strip()
            if existing_role:
                blockers.append(
                    f"resource:{resource.id}:input_execution_policy already declares target_role={existing_role!r}"
                )
            else:
                input_ids.append(resource.id)
        else:
            blockers.append(
                f"resource:{resource.id}:{resource.resource_type} still consumes legacy window_binding_id"
            )

    # A formal Resource Node/edge is executable graph structure.  WB6 does not
    # guess which downstream ports may be removed.  Those projects stay legacy
    # compatible until a later explicit graph-aware migration exists.
    binding_node_ids: list[str] = []
    for node in project.nodes:
        params = dict(node.params or {})
        node_ref = str(params.get("resource_id", "") or "").strip()
        if node.spec == "resource.window_binding" and node_ref in aliases:
            binding_node_ids.append(node.id)
            blockers.append(f"node:{node.id}:resource.window_binding structural reference")
        elif any(str(value or "").strip() in aliases for value in params.values() if isinstance(value, str)):
            blockers.append(f"node:{node.id}:parameter references selected legacy WindowBinding")
    for edge in project.edges:
        if edge.src_node in binding_node_ids or edge.dst_node in binding_node_ids:
            blockers.append(f"edge:{edge.id}:references legacy WindowBinding resource node")

    deduped_blockers = tuple(dict.fromkeys(blockers))
    return WindowTargetBlueprintMigrationPlan(
        binding_resource_id=binding.id,
        binding_id=binding_id,
        target_role=role,
        capture_source_resource_ids=tuple(capture_ids),
        input_policy_resource_ids=tuple(input_ids),
        blocking_references=deduped_blockers,
        removable_binding_resource=not deduped_blockers,
    )


def migrate_legacy_window_binding_to_product_target_role(
    project: BlueprintV2Project,
    *,
    binding_resource_id: str,
    target_role: str = "primary",
) -> WindowTargetBlueprintMigrationResult:
    plan = analyze_legacy_window_binding_migration(
        project,
        binding_resource_id=binding_resource_id,
        target_role=target_role,
    )
    if plan.blocking_references:
        raise WindowTargetBlueprintMigrationError(
            WINDOW_TARGET_BLUEPRINT_MIGRATION_BLOCKED,
            "; ".join(plan.blocking_references),
        )
    if not (plan.capture_source_resource_ids or plan.input_policy_resource_ids):
        raise WindowTargetBlueprintMigrationError(
            WINDOW_TARGET_BLUEPRINT_MIGRATION_NO_CONSUMERS,
            f"window_binding resource {binding_resource_id!r} has no WB6-migratable consumers",
        )

    migrated = BlueprintV2Project.from_dict(deepcopy(project.to_dict()))
    capture_ids = set(plan.capture_source_resource_ids)
    input_ids = set(plan.input_policy_resource_ids)
    for resource in migrated.resources:
        if resource.id in capture_ids or resource.id in input_ids:
            value = dict(resource.value or {})
            value["window_binding_id"] = ""
            value["target_role"] = plan.target_role
            resource.value = value

    migrated.resources = [item for item in migrated.resources if item.id != plan.binding_resource_id]
    return WindowTargetBlueprintMigrationResult(
        project=migrated,
        plan=plan,
        removed_resource_ids=(plan.binding_resource_id,),
    )


__all__ = [
    "WINDOW_TARGET_BLUEPRINT_MIGRATION_SCHEMA",
    "WINDOW_TARGET_BLUEPRINT_MIGRATION_CONTRACT",
    "WINDOW_TARGET_BLUEPRINT_MIGRATION_BLOCKED",
    "WINDOW_TARGET_BLUEPRINT_MIGRATION_NOT_FOUND",
    "WINDOW_TARGET_BLUEPRINT_MIGRATION_NO_CONSUMERS",
    "WindowTargetBlueprintMigrationError",
    "WindowTargetBlueprintMigrationPlan",
    "WindowTargetBlueprintMigrationResult",
    "analyze_legacy_window_binding_migration",
    "migrate_legacy_window_binding_to_product_target_role",
]
