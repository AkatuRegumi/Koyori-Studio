from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import BlueprintV2Project, load_blueprint_v2
from automation_studio.blueprint_v2.models import ProjectCapabilityExport, ProjectCapabilityImport
from automation_studio.project_capability_composition import canonical_port_contracts


def derive_current_capability_export(
    project: BlueprintV2Project,
    *,
    capability_id: str = "project.capability",
) -> ProjectCapabilityExport:
    interface = project.blueprint_interface
    if interface is None:
        raise ValueError("current Blueprint has no canonical interface")
    if not interface.interface_id or not interface.revision_or_hash:
        raise ValueError("canonical interface requires stable interface_id and revision/hash")
    return ProjectCapabilityExport(
        capability_id=str(capability_id or "project.capability"),
        display_name=str(capability_id or "project.capability"),
        interface_id=interface.interface_id,
        interface_revision_or_hash=interface.revision_or_hash,
        capability_revision_or_hash=f"cap:{interface.revision_or_hash}",
        port_contracts=canonical_port_contracts(interface),
    )


def derive_instance_capability_import(
    project: BlueprintV2Project,
    project_path: Path,
    *,
    instance_id: str,
    import_id: str = "import.capability",
) -> ProjectCapabilityImport:
    instance = next(
        (item for item in project.subblueprint_instances if item.instance_id == instance_id),
        None,
    )
    if instance is None:
        raise ValueError(f"canonical child instance not found: {instance_id}")
    reference = next(
        (item for item in project.subblueprints if item.id == instance.definition_ref and item.enabled),
        None,
    )
    if reference is None:
        raise ValueError(f"definition_ref is unresolved: {instance.definition_ref}")
    child = load_blueprint_v2((project_path.parent / reference.path).resolve())
    exports = [item for item in child.project_capability_exports if item.enabled]
    if len(exports) != 1:
        raise ValueError(
            f"child Blueprint must expose exactly one enabled capability export; got {len(exports)}"
        )
    export = exports[0]
    return ProjectCapabilityImport(
        import_id=str(import_id or f"import.{instance_id}"),
        capability_id=export.capability_id,
        instance_id=instance.instance_id,
        pinned_capability_revision_or_hash=export.capability_revision_or_hash,
        expected_port_contracts=dict(export.port_contracts),
    )
