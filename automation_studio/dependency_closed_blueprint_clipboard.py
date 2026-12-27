from __future__ import annotations

"""Dependency-closed Blueprint v2 copy/paste planning.

The Qt workbench owns only selection and presentation.  This module owns the
saved-Blueprint facts required to copy a graph fragment without leaving behind
resource shells, watcher endpoints, or Canonical child-definition references.
It never executes a Blueprint and never introduces a second runtime path.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any, Iterable, Mapping, Sequence

from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Group,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2SubBlueprintRef,
    BlueprintV2Watcher,
    Position,
    SubBlueprintInstance,
)
from automation_studio.formal_resource_authoring import (
    descriptor_for_resource_type,
    get_path,
    set_path,
    validate_project_authoring_resource_closure,
)
from automation_studio.typed_resource_composition import (
    collect_hierarchical_typed_resource_composition,
    typed_resource_domain_identity,
    typed_resource_domain_key,
    typed_resources_equivalent,
)


DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_SCHEMA = "dependency_closed_blueprint_clipboard_v0_1"
DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_CONTRACT = (
    "selected_graph_dependency_closed_hierarchical_typed_resource_domain_identity_collision_safe_v0_3"
)


@dataclass(frozen=True)
class BlueprintClipboardPayload:
    source_document_id: str = ""
    source_project_path: str = ""
    nodes: tuple[dict[str, Any], ...] = ()
    edges: tuple[dict[str, Any], ...] = ()
    groups: tuple[dict[str, Any], ...] = ()
    resources: tuple[dict[str, Any], ...] = ()
    watchers: tuple[dict[str, Any], ...] = ()
    subblueprints: tuple[dict[str, Any], ...] = ()
    instances: tuple[dict[str, Any], ...] = ()
    schema: str = DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_SCHEMA
    contract: str = DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "source_document_id": self.source_document_id,
            "source_project_path": self.source_project_path,
            "nodes": [deepcopy(item) for item in self.nodes],
            "edges": [deepcopy(item) for item in self.edges],
            "groups": [deepcopy(item) for item in self.groups],
            "resources": [deepcopy(item) for item in self.resources],
            "watchers": [deepcopy(item) for item in self.watchers],
            "subblueprints": [deepcopy(item) for item in self.subblueprints],
            "instances": [deepcopy(item) for item in self.instances],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "BlueprintClipboardPayload":
        data = dict(payload or {})
        if data.get("schema") != DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_SCHEMA:
            raise ValueError("unsupported Blueprint clipboard payload")
        return cls(
            source_document_id=str(data.get("source_document_id", "") or ""),
            source_project_path=str(data.get("source_project_path", "") or ""),
            nodes=tuple(deepcopy(data.get("nodes", []) or [])),
            edges=tuple(deepcopy(data.get("edges", []) or [])),
            groups=tuple(deepcopy(data.get("groups", []) or [])),
            resources=tuple(deepcopy(data.get("resources", []) or [])),
            watchers=tuple(deepcopy(data.get("watchers", []) or [])),
            subblueprints=tuple(deepcopy(data.get("subblueprints", []) or [])),
            instances=tuple(deepcopy(data.get("instances", []) or [])),
        )


@dataclass(frozen=True)
class BlueprintClipboardPasteResult:
    project: BlueprintV2Project
    node_ids: tuple[str, ...] = ()
    instance_ids: tuple[str, ...] = ()
    group_ids: tuple[str, ...] = ()
    resource_ids: tuple[str, ...] = ()
    watcher_ids: tuple[str, ...] = ()
    subblueprint_ref_ids: tuple[str, ...] = ()
    reused_resource_count: int = 0


def _resource_domain_identity(resource_type: str, value: Mapping[str, Any] | None) -> tuple[str, str]:
    return typed_resource_domain_identity(resource_type, value)


_RESOURCE_REF_KEY_EXACT = {
    "resource_id",
    "window_binding_id",
    "model_resource_id",
    "capture_source_id",
    "capture_transport_id",
    "output_transport_id",
    "observer_profile_id",
    "controller_profile_id",
    "game_control_profile_id",
    "input_execution_policy_id",
    "supervised_desktop_io_policy_id",
    "evidence_resolution_profile_id",
    "evidence_fusion_profile_id",
    "temporal_scene_profile_id",
}


def _walk_reference_values(value: Any, *, key: str = "") -> Iterable[str]:
    if isinstance(value, Mapping):
        for child_key, child in value.items():
            child_key_text = str(child_key)
            if isinstance(child, str) and (
                child_key_text in _RESOURCE_REF_KEY_EXACT
                or child_key_text.endswith("_resource_id")
            ):
                if child.strip():
                    yield child.strip()
            else:
                yield from _walk_reference_values(child, key=child_key_text)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _walk_reference_values(child, key=key)


def supported_resource_references(value: Any) -> tuple[str, ...]:
    """Shared persisted reference vocabulary for paste and explicit rebinding."""
    return tuple(_walk_reference_values(value))


def rewrite_supported_resource_references(value, *, domain_mapping, outer_mapping=None, identity_key=""):
    return _replace_reference_fields(value, mapping=domain_mapping,
                                     outer_mapping=outer_mapping, identity_key=identity_key)


def _resource_identity_index(resources: Sequence[BlueprintV2Resource]) -> dict[str, BlueprintV2Resource]:
    """Compatibility lookup for dependency discovery.

    Both the outer Blueprint resource ID and the typed domain identity may be
    referenced by saved authoring facts.  Collision planning below uses a
    stricter typed index; this helper intentionally remains a first-match lookup
    for reading one already-valid source document.
    """

    result: dict[str, BlueprintV2Resource] = {}
    for resource in resources:
        result[str(resource.id)] = resource
        _key, identity = _resource_domain_identity(resource.resource_type, resource.value)
        if identity:
            result.setdefault(identity, resource)
    return result


def _resource_domain_key(resource: BlueprintV2Resource) -> tuple[str, str] | None:
    return typed_resource_domain_key(resource)


def _same_resource_facts(left: BlueprintV2Resource, right: BlueprintV2Resource) -> bool:
    # Presentation metadata and the outer record ID are not runtime facts.
    return typed_resources_equivalent(left, right)


def _typed_domain_identity_index(
    resources: Sequence[BlueprintV2Resource],
    *,
    context: str,
) -> dict[tuple[str, str], BlueprintV2Resource]:
    result: dict[tuple[str, str], BlueprintV2Resource] = {}
    for resource in resources:
        key = _resource_domain_key(resource)
        if key is None:
            continue
        existing = result.get(key)
        if existing is not None and existing.id != resource.id:
            raise ValueError(
                f"{context} contains duplicate {key[0]} domain identity {key[1]!r} "
                f"(resources {existing.id!r} and {resource.id!r})"
            )
        result[key] = resource
    return result


def _unique_domain_identity(
    old_identity: str,
    *,
    old_outer_id: str,
    new_outer_id: str,
    occupied: set[str],
) -> str:
    # When creation used one identity for both layers, preserve that relation
    # after cloning.  Otherwise retain the meaningful namespace/prefix and add
    # a deterministic copy suffix instead of replacing it with an unrelated
    # outer record ID.
    if old_identity == old_outer_id:
        candidate = new_outer_id
        if candidate not in occupied:
            occupied.add(candidate)
            return candidate
    root = str(old_identity or new_outer_id)
    candidate = f"{root}_copy"
    if candidate not in occupied:
        occupied.add(candidate)
        return candidate
    index = 2
    while f"{root}_copy_{index}" in occupied:
        index += 1
    candidate = f"{root}_copy_{index}"
    occupied.add(candidate)
    return candidate


def _register_reference_mapping(
    mapping: dict[str, str],
    old: str,
    new: str,
    *,
    context: str,
) -> None:
    if not old:
        return
    previous = mapping.get(old)
    if previous is not None and previous != new:
        raise ValueError(
            f"ambiguous resource identity remap for {old!r}: {previous!r} versus {new!r} "
            f"({context})"
        )
    mapping[old] = new


def _resource_dependency_closure(
    project: BlueprintV2Project,
    seed_ids: Iterable[str],
) -> list[BlueprintV2Resource]:
    by_identity = _resource_identity_index(project.resources)
    queue = [str(item) for item in seed_ids if str(item)]
    result: list[BlueprintV2Resource] = []
    seen_resource_ids: set[str] = set()
    while queue:
        identity = queue.pop(0)
        resource = by_identity.get(identity)
        if resource is None:
            raise ValueError(f"selected graph references missing resource {identity!r}")
        if resource.id in seen_resource_ids:
            continue
        seen_resource_ids.add(resource.id)
        result.append(resource)
        for reference in _walk_reference_values(resource.value):
            if reference in by_identity:
                queue.append(reference)
        descriptor = descriptor_for_resource_type(resource.resource_type)
        if descriptor is not None:
            for contract in descriptor.fields:
                if contract.editor_kind != "resource_ref":
                    continue
                reference = str(get_path(resource.value, contract.path, "") or "").strip()
                if reference and reference in by_identity:
                    queue.append(reference)
    return result



def _resource_dependency_order(
    resources: Sequence[BlueprintV2Resource],
) -> list[BlueprintV2Resource]:
    """Return dependency-first resource order for collision-aware paste planning.

    Reuse decisions are meaningful only after references such as
    ``window_binding_id`` have been mapped to the target facts.  The clipboard
    therefore plans dependencies before consumers instead of comparing raw
    payloads in incidental list order.
    """

    by_id = {str(item.id): item for item in resources}
    by_token: dict[str, BlueprintV2Resource] = dict(by_id)
    for item in resources:
        _key, identity = _resource_domain_identity(item.resource_type, item.value)
        if identity:
            existing = by_token.get(identity)
            if existing is not None and existing.id != item.id:
                raise ValueError(
                    f"Blueprint clipboard payload has ambiguous resource token {identity!r}"
                )
            by_token[identity] = item

    dependencies: dict[str, set[str]] = {str(item.id): set() for item in resources}
    for item in resources:
        refs = set(_walk_reference_values(item.value))
        descriptor = descriptor_for_resource_type(item.resource_type)
        if descriptor is not None:
            for contract in descriptor.fields:
                if contract.editor_kind != "resource_ref":
                    continue
                reference = str(get_path(item.value, contract.path, "") or "").strip()
                if reference:
                    refs.add(reference)
        for reference in refs:
            dependency = by_token.get(reference)
            if dependency is not None and dependency.id != item.id:
                dependencies[item.id].add(dependency.id)

    ordered: list[BlueprintV2Resource] = []
    state: dict[str, int] = {}

    def visit(resource_id: str, trail: tuple[str, ...]) -> None:
        current = state.get(resource_id, 0)
        if current == 2:
            return
        if current == 1:
            cycle = " -> ".join((*trail, resource_id))
            raise ValueError(f"Blueprint clipboard resource dependency cycle: {cycle}")
        state[resource_id] = 1
        for dependency_id in sorted(dependencies.get(resource_id, ())):
            visit(dependency_id, (*trail, resource_id))
        state[resource_id] = 2
        ordered.append(by_id[resource_id])

    for item in resources:
        visit(item.id, ())
    return ordered

def build_dependency_closed_clipboard(
    project: BlueprintV2Project,
    *,
    selected_node_ids: Sequence[str] = (),
    selected_instance_ids: Sequence[str] = (),
    selected_groups: Sequence[BlueprintV2Group] = (),
    registry: Any | None = None,
    source_document_id: str = "",
    source_project_path: str | Path | None = None,
) -> BlueprintClipboardPayload:
    node_map = project.node_map()
    instance_map = {item.instance_id: item for item in project.subblueprint_instances}
    node_ids = [str(item) for item in selected_node_ids if str(item) in node_map]
    instance_ids = [str(item) for item in selected_instance_ids if str(item) in instance_map]
    if not node_ids and not instance_ids:
        raise ValueError("copy selection contains no Blueprint nodes or Canonical instances")

    def is_resource_node(node: BlueprintV2Node) -> bool:
        result = str(node.spec).startswith("resource.")
        if registry is not None:
            try:
                spec = registry.get(node.spec)
                result = "resource_node" in set(spec.capabilities or ())
            except Exception:
                pass
        return result

    # Resource dependencies are authoring facts, not control-flow boundaries.
    # Pull incoming resource-provider nodes into the clipboard automatically so
    # selecting the executable cells of a module cannot leave resource sockets
    # dangling in the target document.
    selected_entities = set(node_ids) | set(instance_ids)
    changed = True
    while changed:
        changed = False
        for edge in project.edges:
            if edge.kind != "resource" or edge.dst_node not in selected_entities:
                continue
            source = node_map.get(edge.src_node)
            if source is None or not is_resource_node(source) or source.id in selected_entities:
                continue
            node_ids.append(source.id)
            selected_entities.add(source.id)
            changed = True

    nodes = [node_map[item] for item in node_ids]
    instances = [instance_map[item] for item in instance_ids]
    edges = [
        edge
        for edge in project.edges
        if edge.src_node in selected_entities and edge.dst_node in selected_entities
    ]

    resource_seed_ids: list[str] = []
    for node in nodes:
        if is_resource_node(node):
            resource_id = str((node.params or {}).get("resource_id", "") or "").strip()
            if not resource_id:
                raise ValueError(f"selected resource node {node.id} has no resource_id binding")
            resource_seed_ids.append(resource_id)
        for reference in _walk_reference_values(node.params):
            resource_seed_ids.append(reference)
    for instance in instances:
        for reference in _walk_reference_values(instance.resource_overrides):
            resource_seed_ids.append(reference)

    resources = _resource_dependency_closure(project, resource_seed_ids)

    # A transitive resource record may have its own visible resource node even
    # when no direct resource edge reaches the selected executable cells (for
    # example WindowBinding referenced by CaptureSource.value).  Carry that
    # authoring surface too so the pasted graph remains editable, not merely
    # compilable.
    closure_resource_ids = {item.id for item in resources}
    for node in project.nodes:
        if node.id in selected_entities or not is_resource_node(node):
            continue
        bound = str((node.params or {}).get("resource_id", "") or "").strip()
        if bound not in closure_resource_ids:
            continue
        node_ids.append(node.id)
        selected_entities.add(node.id)
    nodes = [node_map[item] for item in node_ids]
    edges = [
        edge
        for edge in project.edges
        if edge.src_node in selected_entities and edge.dst_node in selected_entities
    ]

    watchers: list[BlueprintV2Watcher] = []
    for watcher in project.watchers:
        watch_inside = bool(watcher.watch_node) and watcher.watch_node in selected_entities
        target_inside = bool(watcher.target_node) and watcher.target_node in selected_entities
        if watch_inside and (not watcher.target_node or target_inside):
            watchers.append(watcher)

    ref_ids = {item.definition_ref for item in instances if item.definition_ref}
    refs = [item for item in project.subblueprints if item.id in ref_ids]
    missing_refs = sorted(ref_ids - {item.id for item in refs})
    if missing_refs:
        raise ValueError(
            "selected Canonical instance references missing subblueprint definition(s): "
            + ", ".join(missing_refs)
        )

    return BlueprintClipboardPayload(
        source_document_id=str(source_document_id or ""),
        source_project_path=(str(source_project_path) if source_project_path else ""),
        nodes=tuple(deepcopy(item.to_dict()) for item in nodes),
        edges=tuple(deepcopy(item.to_dict()) for item in edges),
        groups=tuple(deepcopy(item.to_dict()) for item in selected_groups),
        resources=tuple(deepcopy(item.to_dict()) for item in resources),
        watchers=tuple(deepcopy(item.to_dict()) for item in watchers),
        subblueprints=tuple(deepcopy(item.to_dict()) for item in refs),
        instances=tuple(deepcopy(item.to_dict()) for item in instances),
    )


def _clean_id(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(value or "")).strip("_")
    return cleaned or fallback


def _unique_id(base: str, occupied: set[str], *, suffix: str = "copy") -> str:
    root = _clean_id(base, "item")
    candidate = f"{root}_{suffix}"
    if candidate not in occupied:
        occupied.add(candidate)
        return candidate
    index = 2
    while f"{root}_{suffix}_{index}" in occupied:
        index += 1
    candidate = f"{root}_{suffix}_{index}"
    occupied.add(candidate)
    return candidate


def _same_resource(left: BlueprintV2Resource, right: BlueprintV2Resource) -> bool:
    # Kept as a local compatibility name for callers/tests written against the
    # first clipboard candidate.  Paste planning must compare resource facts,
    # not require the outer authoring record ID to match.
    return _same_resource_facts(left, right)


def _replace_reference_fields(
    value: Any,
    *,
    mapping: Mapping[str, str],
    outer_mapping: Mapping[str, str] | None = None,
    identity_key: str = "",
    current_key: str = "",
) -> Any:
    """Rewrite typed resource references without conflating two ID layers.

    ``resource_id`` binds an authoring node to ``BlueprintV2Resource.id``.
    Fields such as ``window_binding_id`` or ``capture_source_id`` bind to the
    resource's domain identity.  A legal imported resource can use the same text
    for both layers or different text for each, so paste planning must keep the
    mappings separate.
    """

    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            if (
                isinstance(child, str)
                and key_text != identity_key
                and (
                    key_text in _RESOURCE_REF_KEY_EXACT
                    or key_text.endswith("_resource_id")
                )
            ):
                selected_mapping = outer_mapping if key_text == "resource_id" and outer_mapping is not None else mapping
                result[key_text] = selected_mapping.get(child, child)
            else:
                result[key_text] = _replace_reference_fields(
                    child,
                    mapping=mapping,
                    outer_mapping=outer_mapping,
                    identity_key=identity_key,
                    current_key=key_text,
                )
        return result
    if isinstance(value, list):
        return [
            _replace_reference_fields(
                child,
                mapping=mapping,
                outer_mapping=outer_mapping,
                identity_key=identity_key,
                current_key=current_key,
            )
            for child in value
        ]
    return deepcopy(value)


def _rebase_subblueprint_path(
    ref: BlueprintV2SubBlueprintRef,
    *,
    source_project_path: str,
    target_project_path: str | Path | None,
) -> str:
    if not source_project_path:
        return ref.path
    source_parent = Path(source_project_path).resolve(strict=False).parent
    resolved = (source_parent / ref.path).resolve(strict=False)
    if target_project_path is None:
        raise ValueError(
            "cannot paste a Canonical child-definition reference into an unsaved Blueprint; "
            "save the target Blueprint first"
        )
    target_parent = Path(target_project_path).resolve(strict=False).parent
    return os.path.relpath(resolved, target_parent).replace("\\", "/")


def paste_dependency_closed_clipboard(
    target: BlueprintV2Project,
    payload: BlueprintClipboardPayload | Mapping[str, Any],
    *,
    target_x: float,
    target_y: float,
    paste_index: int = 0,
    target_project_path: str | Path | None = None,
    registry: Any | None = None,
) -> BlueprintClipboardPasteResult:
    if not isinstance(payload, BlueprintClipboardPayload):
        payload = BlueprintClipboardPayload.from_dict(payload)
    source_nodes = [BlueprintV2Node.from_dict(item) for item in payload.nodes]
    source_edges = [BlueprintV2Edge.from_dict(item) for item in payload.edges]
    source_groups = [BlueprintV2Group.from_dict(item) for item in payload.groups]
    source_resources = [BlueprintV2Resource.from_dict(item) for item in payload.resources]
    source_watchers = [BlueprintV2Watcher.from_dict(item) for item in payload.watchers]
    source_refs = [BlueprintV2SubBlueprintRef.from_dict(item) for item in payload.subblueprints]
    source_instances = [SubBlueprintInstance.from_dict(item) for item in payload.instances]
    if not source_nodes and not source_instances:
        raise ValueError("Blueprint clipboard contains no pasteable graph entities")

    candidate = BlueprintV2Project.from_dict(deepcopy(target.to_dict()))

    occupied_resource_ids = {item.id for item in candidate.resources}
    target_resource_by_id = {item.id: item for item in candidate.resources}
    target_domain_index = _typed_domain_identity_index(
        candidate.resources,
        context="target Blueprint",
    )
    hierarchical_domain_index: dict[tuple[str, str], BlueprintV2Resource] = {}
    if (
        registry is not None
        and target_project_path is not None
        and candidate.subblueprint_instances
    ):
        hierarchical = collect_hierarchical_typed_resource_composition(
            candidate,
            registry,
            source_path=target_project_path,
        )
        if hierarchical.issues:
            raise ValueError(
                "target canonical hierarchical resource closure is invalid:\n"
                + "\n".join(item.message for item in hierarchical.issues)
            )
        hierarchical_domain_index = _typed_domain_identity_index(
            list(hierarchical.resources),
            context="target canonical hierarchical resource closure",
        )
    _typed_domain_identity_index(
        source_resources,
        context="Blueprint clipboard payload",
    )
    ordered_source_resources = _resource_dependency_order(source_resources)
    occupied_domain_identities_by_type: dict[str, set[str]] = {}
    for domain_index in (target_domain_index, hierarchical_domain_index):
        for (resource_type, identity), _resource in domain_index.items():
            occupied_domain_identities_by_type.setdefault(resource_type, set()).add(identity)

    resource_outer_map: dict[str, str] = {}
    resource_identity_map: dict[str, str] = {}
    pending_resources: list[BlueprintV2Resource] = []
    reused_resource_count = 0

    for resource in ordered_source_resources:
        source_type = str(resource.resource_type)
        identity_key, old_identity = _resource_domain_identity(source_type, resource.value)

        rebound_value = _replace_reference_fields(
            resource.value,
            mapping=resource_identity_map,
            outer_mapping=resource_outer_map,
            identity_key=identity_key,
        )
        descriptor = descriptor_for_resource_type(source_type)
        if descriptor is not None:
            for contract in descriptor.fields:
                if contract.editor_kind != "resource_ref":
                    continue
                old = str(get_path(rebound_value, contract.path, "") or "")
                if old in resource_identity_map:
                    set_path(rebound_value, contract.path, resource_identity_map[old])

        comparison_resource = deepcopy(resource)
        comparison_resource.value = deepcopy(dict(rebound_value or {}))
        existing_by_outer = target_resource_by_id.get(resource.id)
        domain_key = (source_type, old_identity) if old_identity else None
        existing_by_domain = target_domain_index.get(domain_key) if domain_key is not None else None
        existing_by_hierarchy = (
            hierarchical_domain_index.get(domain_key) if domain_key is not None else None
        )
        hierarchy_equivalent = bool(
            existing_by_hierarchy is not None
            and _same_resource_facts(existing_by_hierarchy, comparison_resource)
        )

        reusable: BlueprintV2Resource | None = None
        if existing_by_outer is not None and _same_resource_facts(existing_by_outer, comparison_resource):
            reusable = existing_by_outer
        elif existing_by_domain is not None:
            domain_comparison = deepcopy(comparison_resource)
            _existing_key, existing_identity = _resource_domain_identity(
                existing_by_domain.resource_type,
                existing_by_domain.value,
            )
            if identity_key and existing_identity:
                domain_comparison.value[identity_key] = existing_identity
            if _same_resource_facts(existing_by_domain, domain_comparison):
                reusable = existing_by_domain

        if reusable is not None:
            resource_outer_map[resource.id] = reusable.id
            _existing_key, existing_identity = _resource_domain_identity(
                reusable.resource_type,
                reusable.value,
            )
            if old_identity:
                _register_reference_mapping(
                    resource_identity_map,
                    old_identity,
                    existing_identity or old_identity,
                    context=f"reuse {resource.id}",
                )
            reused_resource_count += 1
            continue

        new_resource = comparison_resource
        if new_resource.id in occupied_resource_ids:
            new_resource.id = _unique_id(resource.id, occupied_resource_ids)
        else:
            occupied_resource_ids.add(new_resource.id)
        resource_outer_map[resource.id] = new_resource.id

        if old_identity:
            occupied_for_type = occupied_domain_identities_by_type.setdefault(source_type, set())
            if old_identity in occupied_for_type:
                if hierarchy_equivalent:
                    # The recursive child closure already owns an equivalent
                    # typed fact.  Keep the stable identity; canonical
                    # hierarchical composition will merge the two outer records.
                    new_identity = old_identity
                else:
                    new_identity = _unique_domain_identity(
                        old_identity,
                        old_outer_id=resource.id,
                        new_outer_id=new_resource.id,
                        occupied=occupied_for_type,
                    )
            else:
                new_identity = old_identity
                occupied_for_type.add(new_identity)
            new_resource.value[identity_key] = new_identity
            _register_reference_mapping(
                resource_identity_map,
                old_identity,
                new_identity,
                context=f"clone {resource.id}",
            )
            target_domain_index[(source_type, new_identity)] = new_resource

        pending_resources.append(new_resource)
        candidate.resources.append(new_resource)
        target_resource_by_id[new_resource.id] = new_resource

    # The entire candidate must remain one typed domain-identity space before
    # any nodes are added or any Qt undo transaction can begin.  This catches
    # duplicate source_id/transport_id/binding_id/policy_id/profile_id facts at
    # the paste boundary instead of deferring them to extraction or compilation.
    _typed_domain_identity_index(
        candidate.resources,
        context="pasted Blueprint candidate",
    )

    occupied_ref_ids = {item.id for item in candidate.subblueprints}
    target_ref_by_id = {item.id: item for item in candidate.subblueprints}
    ref_map: dict[str, str] = {}
    pasted_ref_ids: list[str] = []
    for ref in source_refs:
        rebased_path = _rebase_subblueprint_path(
            ref,
            source_project_path=payload.source_project_path,
            target_project_path=target_project_path,
        )
        existing = target_ref_by_id.get(ref.id)
        if existing is not None and str(existing.path) == str(rebased_path):
            ref_map[ref.id] = existing.id
            continue
        new_ref = deepcopy(ref)
        new_ref.path = rebased_path
        if existing is not None:
            new_ref.id = _unique_id(ref.id, occupied_ref_ids)
        else:
            occupied_ref_ids.add(new_ref.id)
        ref_map[ref.id] = new_ref.id
        candidate.subblueprints.append(new_ref)
        target_ref_by_id[new_ref.id] = new_ref
        pasted_ref_ids.append(new_ref.id)

    anchor_x_values = [float(item.position.x) for item in source_nodes]
    anchor_y_values = [float(item.position.y) for item in source_nodes]
    anchor_x_values.extend(float(item.position.x) for item in source_instances)
    anchor_y_values.extend(float(item.position.y) for item in source_instances)
    anchor_x_values.extend(float(item.position.x) for item in source_groups)
    anchor_y_values.extend(float(item.position.y) for item in source_groups)
    min_x = min(anchor_x_values) if anchor_x_values else 0.0
    min_y = min(anchor_y_values) if anchor_y_values else 0.0
    paste_offset = 36.0 * int(paste_index)
    origin_x = float(target_x) + paste_offset
    origin_y = float(target_y) + paste_offset

    occupied_entity_ids = {item.id for item in candidate.nodes}
    occupied_entity_ids.update(item.instance_id for item in candidate.subblueprint_instances)
    entity_map: dict[str, str] = {}
    pasted_nodes: list[BlueprintV2Node] = []
    for node in source_nodes:
        new_id = _unique_id(node.id, occupied_entity_ids)
        entity_map[node.id] = new_id
        params = _replace_reference_fields(
            node.params,
            mapping=resource_identity_map,
            outer_mapping=resource_outer_map,
        )
        if isinstance(params, dict):
            bound = str(params.get("resource_id", "") or "")
            if bound in resource_outer_map:
                params["resource_id"] = resource_outer_map[bound]
        pasted_nodes.append(
            BlueprintV2Node(
                id=new_id,
                spec=node.spec,
                title=f"{node.title or node.id} 副本",
                position=Position(
                    origin_x + (float(node.position.x) - min_x),
                    origin_y + (float(node.position.y) - min_y),
                ),
                params=deepcopy(params),
                enabled=node.enabled,
                note=node.note,
                ui=deepcopy(node.ui),
            )
        )

    pasted_instances: list[SubBlueprintInstance] = []
    for instance in source_instances:
        new_id = _unique_id(instance.instance_id, occupied_entity_ids)
        entity_map[instance.instance_id] = new_id
        new_instance = deepcopy(instance)
        new_instance.instance_id = new_id
        new_instance.definition_ref = ref_map.get(instance.definition_ref, instance.definition_ref)
        new_instance.resource_overrides = {
            str(port_id): (
                resource_outer_map.get(value, resource_identity_map.get(value, value))
                if isinstance(value, str)
                else _replace_reference_fields(
                    value,
                    mapping=resource_identity_map,
                    outer_mapping=resource_outer_map,
                )
            )
            for port_id, value in dict(instance.resource_overrides or {}).items()
        }
        new_instance.position = Position(
            origin_x + (float(instance.position.x) - min_x),
            origin_y + (float(instance.position.y) - min_y),
        )
        pasted_instances.append(new_instance)

    occupied_edge_ids = {item.id for item in candidate.edges}
    pasted_edges: list[BlueprintV2Edge] = []
    for edge in source_edges:
        if edge.src_node not in entity_map or edge.dst_node not in entity_map:
            raise ValueError(
                "BLUEPRINT_CLIPBOARD_EDGE_ENDPOINT_NOT_CLOSED: "
                f"edge {edge.id!r} references unmapped endpoints "
                f"{edge.src_node!r}->{edge.dst_node!r}"
            )
        pasted_edges.append(
            BlueprintV2Edge(
                id=_unique_id(edge.id, occupied_edge_ids),
                kind=edge.kind,
                src_node=entity_map[edge.src_node],
                src_port=edge.src_port,
                dst_node=entity_map[edge.dst_node],
                dst_port=edge.dst_port,
                enabled=edge.enabled,
                label=edge.label,
                note=edge.note,
            )
        )

    for instance in pasted_instances:
        snapshot = instance.pinned_interface_snapshot
        if snapshot is None:
            continue
        for port in snapshot.ports:
            if port.direction != "input" or not port.required or port.default is not None:
                continue
            has_edge = any(
                edge.dst_node == instance.instance_id
                and edge.dst_port == port.interface_port_id
                for edge in pasted_edges
            )
            has_override = port.interface_port_id in instance.parameter_overrides or port.interface_port_id in instance.resource_overrides
            if not has_edge and not has_override:
                raise ValueError(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_REQUIRED_INPUT_UNBOUND "
                    f"(instance={instance.instance_id}, port={port.interface_port_id}): "
                    "copy the incoming boundary edge too, or bind the required interface after paste"
                )

    occupied_group_ids = {item.id for item in candidate.groups}
    pasted_groups: list[BlueprintV2Group] = []
    for group in source_groups:
        mapped_nodes = [entity_map[item] for item in group.node_ids if item in entity_map]
        if not mapped_nodes:
            continue
        new_group = deepcopy(group)
        new_group.id = _unique_id(group.id, occupied_group_ids)
        new_group.title = f"{group.title or group.id} 副本"
        new_group.node_ids = mapped_nodes
        new_group.position = Position(
            origin_x + (float(group.position.x) - min_x),
            origin_y + (float(group.position.y) - min_y),
        )
        pasted_groups.append(new_group)

    occupied_watcher_ids = {item.id for item in candidate.watchers}
    pasted_watchers: list[BlueprintV2Watcher] = []
    for watcher in source_watchers:
        if watcher.watch_node and watcher.watch_node not in entity_map:
            continue
        if watcher.target_node and watcher.target_node not in entity_map:
            continue
        new_watcher = deepcopy(watcher)
        new_watcher.id = _unique_id(watcher.id, occupied_watcher_ids)
        new_watcher.name = f"{watcher.name or watcher.id} 副本"
        new_watcher.watch_node = entity_map.get(watcher.watch_node, watcher.watch_node)
        new_watcher.target_node = entity_map.get(watcher.target_node, watcher.target_node)
        pasted_watchers.append(new_watcher)

    candidate.nodes.extend(pasted_nodes)
    candidate.subblueprint_instances.extend(pasted_instances)
    candidate.edges.extend(pasted_edges)
    candidate.groups.extend(pasted_groups)
    candidate.watchers.extend(pasted_watchers)

    resource_ids = {item.id for item in candidate.resources}
    for node in pasted_nodes:
        if not str(node.spec).startswith("resource."):
            continue
        resource_id = str((node.params or {}).get("resource_id", "") or "").strip()
        if not resource_id or resource_id not in resource_ids:
            raise ValueError(
                f"pasted resource node {node.id} references missing resource {resource_id!r}"
            )

    resource_errors = validate_project_authoring_resource_closure(candidate)
    if resource_errors:
        raise ValueError("pasted resource closure is invalid:\n" + "\n".join(resource_errors))

    return BlueprintClipboardPasteResult(
        project=candidate,
        node_ids=tuple(item.id for item in pasted_nodes),
        instance_ids=tuple(item.instance_id for item in pasted_instances),
        group_ids=tuple(item.id for item in pasted_groups),
        resource_ids=tuple(item.id for item in pending_resources),
        watcher_ids=tuple(item.id for item in pasted_watchers),
        subblueprint_ref_ids=tuple(pasted_ref_ids),
        reused_resource_count=reused_resource_count,
    )


__all__ = [
    "DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_CONTRACT",
    "DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_SCHEMA",
    "BlueprintClipboardPasteResult",
    "BlueprintClipboardPayload",
    "build_dependency_closed_clipboard",
    "paste_dependency_closed_clipboard",
]
