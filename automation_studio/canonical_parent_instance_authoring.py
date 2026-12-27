from __future__ import annotations

"""Qt-free authoring helpers for one canonical parent SubBlueprintInstance.

This module creates only parent Blueprint v2 editing facts: a project-relative child
reference and one pinned ``SubBlueprintInstance``.  It never saves either document,
creates RuntimePlan objects, invokes the Runner, or performs a cross-document
transaction.  The child definition must already be saved with a valid canonical
Blueprint interface.
"""

from copy import deepcopy
from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Iterable

from automation_studio.blueprint_v2 import (
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    SubBlueprintInstance,
    load_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_authoring_contract import validate_blueprint_definition_document
from automation_studio.canonical_blueprint_interface import validate_canonical_blueprint_interface
from automation_studio.nodes import NodeRegistry
from automation_studio.subblueprint_contract import strip_blueprint_json_suffix

_STABLE_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class CanonicalParentInstanceCreationPlan:
    child_path: Path
    child_name: str
    reference: BlueprintV2SubBlueprintRef
    instance: SubBlueprintInstance
    reference_created: bool
    input_port_ids: tuple[str, ...]
    output_port_ids: tuple[str, ...]


def _clean_identifier(text: str, *, fallback: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", str(text or "")).strip("_").lower()
    if not value:
        value = fallback
    if value[0].isdigit():
        value = f"child_{value}"
    return value


def _unique_id(base: str, occupied: Iterable[str]) -> str:
    folded = {str(item).casefold() for item in occupied}
    candidate = base
    index = 2
    while candidate.casefold() in folded:
        candidate = f"{base}_{index}"
        index += 1
    return candidate


def suggest_reference_id(project: BlueprintV2Project, child_path: str | Path) -> str:
    path = Path(child_path)
    base = _clean_identifier(strip_blueprint_json_suffix(path.name), fallback="child_blueprint")
    return _unique_id(base, (item.id for item in project.subblueprints))


def suggest_instance_id(
    project: BlueprintV2Project,
    reference_id: str,
) -> str:
    base = _clean_identifier(reference_id, fallback="child_instance")
    occupied = [node.id for node in project.nodes]
    occupied.extend(item.instance_id for item in project.subblueprint_instances)
    return _unique_id(base, occupied)


def _resolved_reference_path(parent_path: Path, ref: BlueprintV2SubBlueprintRef) -> Path:
    return (parent_path.parent / str(ref.path or "")).resolve(strict=False)


def _validate_requested_id(value: str, label: str) -> str:
    result = str(value or "").strip()
    if not _STABLE_ID_RE.fullmatch(result):
        raise ValueError(
            f"{label} must start with an ASCII letter or underscore and contain only "
            f"ASCII letters, digits and underscores: {result!r}"
        )
    return result


def plan_canonical_parent_instance_creation(
    parent_project: BlueprintV2Project,
    *,
    parent_path: str | Path,
    child_path: str | Path,
    registry: NodeRegistry,
    reference_id: str = "",
    instance_id: str = "",
    display_name: str = "",
    position: Position | None = None,
    reuse_existing_reference: bool = True,
) -> CanonicalParentInstanceCreationPlan:
    parent_file = Path(parent_path).resolve(strict=False)
    child_file = Path(child_path).resolve(strict=False)
    if not parent_file.name:
        raise ValueError("a saved parent Blueprint path is required")
    if child_file == parent_file:
        raise ValueError("a Blueprint cannot instantiate itself")
    if not child_file.exists():
        raise ValueError(f"saved child Blueprint does not exist: {child_file}")

    child = load_blueprint_v2(child_file)
    validate_blueprint_definition_document(
        child,
        registry,
        source_path=child_file,
    ).require_ok()
    interface = child.blueprint_interface
    if interface is None:
        raise ValueError("saved child Blueprint has no canonical blueprint_interface")
    interface_report = validate_canonical_blueprint_interface(child, registry)
    if not interface_report.ok:
        raise ValueError("\n".join(item.format() for item in interface_report.issues))
    definition_id = str(interface.definition_document_id or "").strip()
    revision = str(interface.revision_or_hash or "").strip()
    if not definition_id or not revision:
        raise ValueError("saved child canonical interface is missing definition identity or revision")

    try:
        relative_path = os.path.relpath(child_file, parent_file.parent).replace("\\", "/")
    except ValueError as exc:
        raise ValueError("parent and child Blueprints must be on the same filesystem volume") from exc

    by_id = {str(item.id): item for item in parent_project.subblueprints}
    by_folded_id = {str(item.id).casefold(): item for item in parent_project.subblueprints}
    same_path = next(
        (
            item
            for item in parent_project.subblueprints
            if _resolved_reference_path(parent_file, item) == child_file
        ),
        None,
    )
    requested_reference = str(reference_id or "").strip()
    chosen_reference: BlueprintV2SubBlueprintRef
    reference_created = False

    if requested_reference:
        requested_reference = _validate_requested_id(requested_reference, "reference_id")
        existing = by_id.get(requested_reference) or by_folded_id.get(requested_reference.casefold())
        if existing is not None:
            if _resolved_reference_path(parent_file, existing) != child_file:
                raise ValueError(
                    f"reference_id {requested_reference!r} already points to another child Blueprint"
                )
            if not existing.enabled:
                raise ValueError(f"reference_id {requested_reference!r} is disabled")
            chosen_reference = deepcopy(existing)
        elif same_path is not None and reuse_existing_reference:
            if not same_path.enabled:
                raise ValueError(f"existing child reference {same_path.id!r} is disabled")
            chosen_reference = deepcopy(same_path)
        else:
            chosen_reference = BlueprintV2SubBlueprintRef(
                id=requested_reference,
                path=relative_path,
                alias=str(display_name or child.name or "").strip(),
                enabled=True,
                note="V4.314-D canonical instance authoring",
            )
            reference_created = True
    elif same_path is not None and reuse_existing_reference:
        if not same_path.enabled:
            raise ValueError(f"existing child reference {same_path.id!r} is disabled")
        chosen_reference = deepcopy(same_path)
    else:
        chosen_reference = BlueprintV2SubBlueprintRef(
            id=suggest_reference_id(parent_project, child_file),
            path=relative_path,
            alias=str(display_name or child.name or "").strip(),
            enabled=True,
            note="V4.314-D canonical instance authoring",
        )
        reference_created = True

    requested_instance = str(instance_id or "").strip()
    if not requested_instance:
        requested_instance = suggest_instance_id(parent_project, chosen_reference.id)
    requested_instance = _validate_requested_id(requested_instance, "instance_id")
    occupied = {str(node.id).casefold() for node in parent_project.nodes}
    occupied.update(str(item.instance_id).casefold() for item in parent_project.subblueprint_instances)
    if requested_instance.casefold() in occupied:
        raise ValueError(f"instance_id collides with an existing graph object: {requested_instance}")

    metadata = {
        "display_name": str(display_name or child.name or requested_instance).strip(),
        "semantic_role": "subblueprint",
        "definition_name": str(child.name or "").strip(),
    }
    instance = SubBlueprintInstance(
        instance_id=requested_instance,
        definition_ref=str(chosen_reference.id),
        resolved_definition_document_id=definition_id,
        pinned_interface_revision_or_hash=revision,
        pinned_interface_snapshot=deepcopy(interface),
        position=deepcopy(position or Position()),
        semantic_role_metadata=metadata,
    )
    return CanonicalParentInstanceCreationPlan(
        child_path=child_file,
        child_name=str(child.name or ""),
        reference=chosen_reference,
        instance=instance,
        reference_created=reference_created,
        input_port_ids=tuple(
            str(item.interface_port_id)
            for item in interface.ports
            if str(item.direction) == "input"
        ),
        output_port_ids=tuple(
            str(item.interface_port_id)
            for item in interface.ports
            if str(item.direction) == "output"
        ),
    )


def apply_canonical_parent_instance_creation(
    parent_project: BlueprintV2Project,
    plan: CanonicalParentInstanceCreationPlan,
) -> SubBlueprintInstance:
    if plan.reference_created:
        parent_project.subblueprints.append(deepcopy(plan.reference))
    parent_project.subblueprint_instances.append(deepcopy(plan.instance))
    return parent_project.subblueprint_instances[-1]


__all__ = [
    "CanonicalParentInstanceCreationPlan",
    "suggest_reference_id",
    "suggest_instance_id",
    "plan_canonical_parent_instance_creation",
    "apply_canonical_parent_instance_creation",
]
