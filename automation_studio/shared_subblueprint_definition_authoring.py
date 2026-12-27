from __future__ import annotations

"""Shared child-definition authoring and explicit instance detachment helpers.

The helpers in this module own only saved Blueprint v2 editing facts.  They do not
compile RuntimePlan objects, invoke the Runner, create a Qt-only graph, or pretend
that copying two files is one cross-document atomic transaction.

Detachment is deliberately two phase:

1. ``copy_saved_child_definition`` writes a new, independently identified child
   Blueprint file.
2. ``plan_instance_definition_rebind`` validates the parent-side rebind, and
   ``apply_instance_definition_rebind`` changes only the selected parent instance.

If phase two fails, the copied child remains as an explicit unreferenced file and
callers must report that fact instead of deleting or corrupting either source.
"""

from copy import deepcopy
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Callable
from uuid import uuid4

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceDefinition,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    SubBlueprintInstance,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_authoring_contract import (
    validate_blueprint_definition_document,
)
from automation_studio.canonical_blueprint_interface import (
    validate_canonical_blueprint_interface,
)
from automation_studio.canonical_interface_authoring import (
    apply_canonical_interface_definition,
)
from automation_studio.canonical_parent_instance_authoring import (
    suggest_reference_id,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.project_editing_identity import (
    duplicate_project_with_new_identity,
    require_project_uid,
)


@dataclass(frozen=True, slots=True)
class DetachedDefinitionCopyResult:
    source_path: Path
    target_path: Path
    project: BlueprintV2Project
    project_uid: str
    definition_document_id: str
    interface_id: str
    interface_revision_or_hash: str


@dataclass(frozen=True, slots=True)
class InstanceDefinitionRebindPlan:
    instance_id: str
    target_child_path: Path
    reference: BlueprintV2SubBlueprintRef
    reference_created: bool
    old_definition_ref: str
    old_definition_document_id: str
    old_interface_revision_or_hash: str
    new_definition_document_id: str
    new_interface_revision_or_hash: str
    new_interface_snapshot: BlueprintInterfaceDefinition
    connected_port_ids: tuple[tuple[str, str], ...]


def _resolved_reference_path(
    parent_path: Path,
    reference: BlueprintV2SubBlueprintRef,
) -> Path:
    return (
        parent_path.parent / str(reference.path or "").replace("\\", "/")
    ).resolve(strict=False)


def _interface_ports(project: BlueprintV2Project) -> dict[str, object]:
    interface = project.blueprint_interface
    if interface is None:
        return {}
    return {
        str(port.interface_port_id): port
        for port in interface.ports
        if str(port.interface_port_id)
    }


def _connected_instance_ports(
    parent_project: BlueprintV2Project,
    instance_id: str,
) -> tuple[tuple[str, str], ...]:
    connected: set[tuple[str, str]] = set()
    target = str(instance_id or "")
    for edge in parent_project.edges:
        if str(edge.dst_node) == target:
            connected.add((str(edge.dst_port), "input"))
        if str(edge.src_node) == target:
            connected.add((str(edge.src_port), "output"))
    return tuple(sorted(connected))


def _assert_connected_interface_compatible(
    *,
    old_child: BlueprintV2Project,
    new_child: BlueprintV2Project,
    connected_ports: tuple[tuple[str, str], ...],
) -> None:
    old_ports = _interface_ports(old_child)
    new_ports = _interface_ports(new_child)
    incompatible: list[str] = []
    for port_id, direction in connected_ports:
        old = old_ports.get(port_id)
        new = new_ports.get(port_id)
        if old is None or new is None:
            incompatible.append(f"{direction} {port_id}: port missing")
            continue
        old_facts = (
            str(getattr(old, "direction", "")),
            str(getattr(old, "edge_kind", "")),
            str(getattr(old, "port_type", "")),
        )
        new_facts = (
            str(getattr(new, "direction", "")),
            str(getattr(new, "edge_kind", "")),
            str(getattr(new, "port_type", "")),
        )
        if old_facts != new_facts or old_facts[0] != direction:
            incompatible.append(
                f"{direction} {port_id}: {old_facts!r} -> {new_facts!r}"
            )
    if incompatible:
        raise ValueError(
            "DETACHED_DEFINITION_PARENT_EDGE_INCOMPATIBLE: "
            + "; ".join(incompatible)
        )


def copy_saved_child_definition(
    source_path: str | Path,
    target_path: str | Path,
    registry: NodeRegistry,
    *,
    uid_factory: Callable[[], str] | None = None,
) -> DetachedDefinitionCopyResult:
    """Write one independently identified copy of a saved child definition.

    Revision E4 keeps the first implementation in the same directory as the source
    so existing child-local references retain their exact meaning.  A later explicit
    migration can rebase nested references; silently copying to an unrelated folder
    would be unsafe.
    """

    source = Path(source_path).resolve(strict=False)
    target = Path(target_path).resolve(strict=False)
    if not source.exists():
        raise ValueError(f"saved child Blueprint does not exist: {source}")
    if target == source:
        raise ValueError("detached child target must differ from the source file")
    if target.exists():
        raise ValueError(f"detached child target already exists: {target}")
    if target.parent != source.parent:
        raise ValueError(
            "DETACHED_DEFINITION_TARGET_DIRECTORY_UNSUPPORTED: "
            "Revision E4 requires the copy beside the source so nested relative "
            "references cannot silently change meaning"
        )

    source_project = load_blueprint_v2(source)
    validate_blueprint_definition_document(
        source_project,
        registry,
        source_path=source,
    ).require_ok()
    if source_project.blueprint_interface is None:
        raise ValueError("saved child Blueprint has no canonical blueprint_interface")

    clone_kwargs = {}
    if uid_factory is not None:
        clone_kwargs["uid_factory"] = uid_factory
    clone = duplicate_project_with_new_identity(source_project, **clone_kwargs)
    new_uid = require_project_uid(clone)
    clone.name = str(clone.name or source.stem) + " Copy"

    cloned_interface = deepcopy(source_project.blueprint_interface)
    cloned_interface.interface_id = f"interface:{new_uid}"
    cloned_interface.definition_document_id = f"blueprint:{new_uid}"
    applied_interface = apply_canonical_interface_definition(
        clone,
        cloned_interface,
        registry,
    )

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp-{uuid4().hex}")
    try:
        save_blueprint_v2(clone, temporary)
        reloaded = load_blueprint_v2(temporary)
        validate_blueprint_definition_document(
            reloaded,
            registry,
            source_path=target,
        ).require_ok()
        interface_report = validate_canonical_blueprint_interface(reloaded, registry)
        if not interface_report.ok:
            raise ValueError(
                "\n".join(issue.format() for issue in interface_report.issues)
            )
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()

    return DetachedDefinitionCopyResult(
        source_path=source,
        target_path=target,
        project=clone,
        project_uid=new_uid,
        definition_document_id=str(applied_interface.definition_document_id),
        interface_id=str(applied_interface.interface_id),
        interface_revision_or_hash=str(applied_interface.revision_or_hash),
    )


def plan_instance_definition_rebind(
    parent_project: BlueprintV2Project,
    *,
    parent_path: str | Path,
    instance_id: str,
    target_child_path: str | Path,
    registry: NodeRegistry,
) -> InstanceDefinitionRebindPlan:
    """Validate the parent-side second phase without mutating the parent."""

    parent_file = Path(parent_path).resolve(strict=False)
    target_file = Path(target_child_path).resolve(strict=False)
    if not target_file.exists():
        raise ValueError(f"detached child Blueprint does not exist: {target_file}")

    target_instance_id = str(instance_id or "").strip()
    instance = next(
        (
            candidate
            for candidate in parent_project.subblueprint_instances
            if str(candidate.instance_id) == target_instance_id
        ),
        None,
    )
    if instance is None:
        raise ValueError(f"unknown SubBlueprintInstance: {target_instance_id}")

    references = {
        str(reference.id): reference
        for reference in parent_project.subblueprints
        if str(reference.id)
    }
    old_reference = references.get(str(instance.definition_ref or ""))
    if old_reference is None:
        raise ValueError(
            f"selected instance definition_ref is missing: {instance.definition_ref!r}"
        )
    old_child_path = _resolved_reference_path(parent_file, old_reference)
    if not old_child_path.exists():
        raise ValueError(f"selected instance source child is missing: {old_child_path}")

    old_child = load_blueprint_v2(old_child_path)
    new_child = load_blueprint_v2(target_file)
    validate_blueprint_definition_document(
        new_child,
        registry,
        source_path=target_file,
    ).require_ok()
    new_interface = new_child.blueprint_interface
    old_interface = old_child.blueprint_interface
    if old_interface is None or new_interface is None:
        raise ValueError("old or detached child canonical interface is missing")
    if (
        str(instance.resolved_definition_document_id or "")
        != str(old_interface.definition_document_id or "")
        or str(instance.pinned_interface_revision_or_hash or "")
        != str(old_interface.revision_or_hash or "")
    ):
        raise ValueError(
            "DETACHED_DEFINITION_SOURCE_INTERFACE_STALE: explicitly repin the "
            "selected instance before detaching"
        )

    connected_ports = _connected_instance_ports(parent_project, target_instance_id)
    _assert_connected_interface_compatible(
        old_child=old_child,
        new_child=new_child,
        connected_ports=connected_ports,
    )

    existing_reference = next(
        (
            reference
            for reference in parent_project.subblueprints
            if _resolved_reference_path(parent_file, reference) == target_file
        ),
        None,
    )
    reference_created = existing_reference is None
    if existing_reference is None:
        relative_path = os.path.relpath(target_file, parent_file.parent).replace(
            "\\", "/"
        )
        reference = BlueprintV2SubBlueprintRef(
            id=suggest_reference_id(parent_project, target_file),
            path=relative_path,
            alias=str(new_child.name or target_file.stem),
            enabled=True,
            note="V4.314-E4 detached shared child definition",
        )
    else:
        if not bool(existing_reference.enabled):
            raise ValueError(
                f"existing detached child reference is disabled: {existing_reference.id}"
            )
        reference = deepcopy(existing_reference)

    return InstanceDefinitionRebindPlan(
        instance_id=target_instance_id,
        target_child_path=target_file,
        reference=reference,
        reference_created=reference_created,
        old_definition_ref=str(instance.definition_ref or ""),
        old_definition_document_id=str(
            instance.resolved_definition_document_id or ""
        ),
        old_interface_revision_or_hash=str(
            instance.pinned_interface_revision_or_hash or ""
        ),
        new_definition_document_id=str(new_interface.definition_document_id or ""),
        new_interface_revision_or_hash=str(new_interface.revision_or_hash or ""),
        new_interface_snapshot=deepcopy(new_interface),
        connected_port_ids=connected_ports,
    )


def apply_instance_definition_rebind(
    parent_project: BlueprintV2Project,
    plan: InstanceDefinitionRebindPlan,
) -> SubBlueprintInstance:
    """Apply only the selected instance's parent-owned second phase."""

    instance = next(
        (
            candidate
            for candidate in parent_project.subblueprint_instances
            if str(candidate.instance_id) == str(plan.instance_id)
        ),
        None,
    )
    if instance is None:
        raise ValueError(f"unknown SubBlueprintInstance: {plan.instance_id}")
    if (
        str(instance.definition_ref or "") != plan.old_definition_ref
        or str(instance.resolved_definition_document_id or "")
        != plan.old_definition_document_id
        or str(instance.pinned_interface_revision_or_hash or "")
        != plan.old_interface_revision_or_hash
    ):
        raise ValueError(
            "DETACHED_DEFINITION_PARENT_CHANGED_AFTER_PLAN: parent facts no longer "
            "match the validated rebind plan"
        )

    if plan.reference_created:
        if any(
            str(reference.id).casefold() == str(plan.reference.id).casefold()
            for reference in parent_project.subblueprints
        ):
            raise ValueError(
                f"detached child reference id now collides: {plan.reference.id}"
            )
        parent_project.subblueprints.append(deepcopy(plan.reference))

    instance.definition_ref = str(plan.reference.id)
    instance.resolved_definition_document_id = str(
        plan.new_definition_document_id
    )
    instance.pinned_interface_revision_or_hash = str(
        plan.new_interface_revision_or_hash
    )
    instance.pinned_interface_snapshot = deepcopy(plan.new_interface_snapshot)
    return instance


def instances_referencing_exact_definition(
    project: BlueprintV2Project,
    *,
    parent_path: str | Path,
    definition_path: str | Path,
    definition_document_id: str = "",
) -> tuple[str, ...]:
    """Return exact parent instance identities for one saved child definition."""

    parent_file = Path(parent_path).resolve(strict=False)
    target_path = Path(definition_path).resolve(strict=False)
    target_document_id = str(definition_document_id or "")
    references = {
        str(reference.id): reference
        for reference in project.subblueprints
        if str(reference.id)
    }
    matches: list[str] = []
    for instance in project.subblueprint_instances:
        reference = references.get(str(instance.definition_ref or ""))
        if reference is None:
            continue
        if _resolved_reference_path(parent_file, reference) != target_path:
            continue
        if target_document_id and str(
            instance.resolved_definition_document_id or ""
        ) != target_document_id:
            continue
        matches.append(str(instance.instance_id or ""))
    return tuple(sorted(item for item in matches if item))


__all__ = [
    "DetachedDefinitionCopyResult",
    "InstanceDefinitionRebindPlan",
    "copy_saved_child_definition",
    "plan_instance_definition_rebind",
    "apply_instance_definition_rebind",
    "instances_referencing_exact_definition",
]
