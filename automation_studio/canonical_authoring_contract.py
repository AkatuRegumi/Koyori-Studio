from __future__ import annotations

import hashlib
import json
from pathlib import Path
from automation_studio.blueprint_v2.serializer import parse_blueprint_v2
from typing import Iterable

from automation_studio.blueprint_v2 import BlueprintV2Project, validate_blueprint_v2
from automation_studio.blueprint_v2.validator import ValidationResult
from automation_studio.blueprint_authoring_query import (
    BlueprintAuthoringQueryRequest,
    find_admissible_blueprint_nodes,
    query_blueprint_authoring_capabilities,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.runtime_plan import (
    RuntimePlan,
    RuntimePlanCompileError,
    compile_blueprint_v2_to_runtime_plan,
)




def atomic_compile_inputs(project, path, root):
    """Exact local inputs for a single key atom or its single structural parent."""
    files = [(path, hashlib.sha256(root).digest())]
    if project.subblueprints:
        if (len(project.subblueprints) != 1 or len(project.subblueprint_instances) != 1
                or project.nodes or project.resources or project.watchers):
            return None
        instance = project.subblueprint_instances[0]
        if any(item.instance_id != instance.instance_id for item in project.project_capability_imports):
            return None
        child = (path.parent / project.subblueprints[0].path).resolve()
        body = child.read_bytes()
        files.append((child, hashlib.sha256(body).digest()))
        project = parse_blueprint_v2(json.loads(body))
    # Only self-contained sensor profiles: no paths to external model/template assets.
    allowed = {"output_transport", "capture_source", "observer_profile", "supervised_desktop_io_policy"}
    for resource in project.resources:
        if resource.resource_type not in allowed:
            return None
        if resource.resource_type == "observer_profile":
            observers = resource.value.get("observers", ())
            if not observers or any(o.get("observer_type") != "rgb_color_region" for o in observers):
                return None
    if (project.subblueprints or project.subblueprint_instances or project.project_capability_imports
            or project.watchers or [n.spec for n in project.nodes if not n.spec.startswith("resource.")
                                    and n.spec != "orchestrator.scene_state_source"] != ["input.key_press"]):
        return None
    return files


class BlueprintAuthoringCompileError(ValueError):
    """Authoring-boundary wrapper for canonical compiler diagnostics.

    Authoring surfaces may consume structured compiler facts, but they must not
    import the runtime_plan package merely to catch its concrete exception type.
    The canonical authoring contract owns that translation boundary.
    """

    def __init__(self, message: str, diagnostics: object) -> None:
        normalized = tuple(diagnostics or ())
        if not normalized:
            raise ValueError("BlueprintAuthoringCompileError requires diagnostics")
        self.diagnostics = normalized
        super().__init__(str(message or "Blueprint authoring compile preview failed"))

    @property
    def code(self) -> str:
        return str(getattr(self.diagnostics[0], "code", "BLUEPRINT_AUTHORING_COMPILE_FAILED"))


def normalize_blueprint_source_path(source_path: str | Path | None) -> str | None:
    if source_path is None:
        return None
    text = str(source_path).strip()
    return text or None


def validate_blueprint_authoring_document(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None,
    execution_context: str | None = None,
    available_host_capabilities: Iterable[str] | None = None,
) -> ValidationResult:
    """Validate one authoring document with its saved-definition resolution context."""

    return validate_blueprint_v2(
        project,
        registry,
        source_path=normalize_blueprint_source_path(source_path),
        execution_context=execution_context,
        available_host_capabilities=available_host_capabilities,
    )



def validate_blueprint_definition_document(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None,
) -> ValidationResult:
    """Validate a saved child definition without pretending it is a root run.

    Canonical child/capability definitions are entered through their published
    ``blueprint_interface`` when flattened into a parent RuntimePlan, so they do
    not require an independent ``project.entry_node``.  Legacy executable child
    Blueprints remain valid when they do declare an entry node.  A document with
    neither an entry node nor a canonical interface is still rejected.
    """

    result = validate_blueprint_v2(
        project,
        registry,
        source_path=normalize_blueprint_source_path(source_path),
        require_entry_node=False,
    )
    if not str(project.entry_node or "").strip() and project.blueprint_interface is None:
        result.errors.insert(
            0,
            "project child definition requires entry_node or canonical blueprint_interface",
        )
    return result

def compile_blueprint_authoring_preview(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None,
    include_legacy_subblueprint_call_plan: bool = False,
    subblueprint_max_depth: int = 32,
    execution_context: str | None = None,
    available_host_capabilities: Iterable[str] | None = None,
) -> RuntimePlan:
    """Compile a readonly preview through the standard compiler.

    This helper owns no Runner and no Qt orchestration.  It only prevents saved
    hierarchical documents from losing their definition-resolution source path in
    CLI and UI validation/preview call sites.
    """

    try:
        return compile_blueprint_v2_to_runtime_plan(
            project,
            registry,
            source_path=normalize_blueprint_source_path(source_path),
            include_subblueprint_call_plan=bool(include_legacy_subblueprint_call_plan),
            subblueprint_max_depth=max(1, int(subblueprint_max_depth or 32)),
            execution_context=execution_context,
            available_host_capabilities=available_host_capabilities,
        )
    except RuntimePlanCompileError as exc:
        raise BlueprintAuthoringCompileError(str(exc), exc.diagnostics) from exc


__all__ = [
    "BlueprintAuthoringCompileError",
    "normalize_blueprint_source_path",
    "validate_blueprint_authoring_document",
    "validate_blueprint_definition_document",
    "compile_blueprint_authoring_preview",
    "query_blueprint_authoring_manifest",
    "query_admissible_blueprint_authoring_candidates",
]


def query_blueprint_authoring_manifest(
    registry: NodeRegistry,
    *,
    execution_context: str | None = None,
    available_host_capabilities: Iterable[str] | None = None,
    search: str = "",
    spec_ids: Iterable[str] = (),
    categories: Iterable[str] = (),
    capabilities: Iterable[str] = (),
    role_tags: Iterable[str] = (),
    include_non_authoring: bool = False,
    admissible_only: bool = False,
    limit: int = 256,
) -> dict[str, object]:
    """Canonical authoring-boundary projection for human/Brain discovery.

    The projection is derived from NodeRegistry/NodeSpec truth only. It has no
    compile, materialization, Runner or fallback authority.
    """

    request = BlueprintAuthoringQueryRequest.build(
        execution_context=execution_context,
        available_host_capabilities=available_host_capabilities,
        search=search,
        spec_ids=spec_ids,
        categories=categories,
        capabilities=capabilities,
        role_tags=role_tags,
        include_non_authoring=include_non_authoring,
        admissible_only=admissible_only,
        limit=limit,
    )
    return query_blueprint_authoring_capabilities(registry, request)


def query_admissible_blueprint_authoring_candidates(
    registry: NodeRegistry,
    *,
    execution_context: str,
    available_host_capabilities: Iterable[str],
    search: str = "",
    spec_ids: Iterable[str] = (),
    categories: Iterable[str] = (),
    capabilities: Iterable[str] = (),
    role_tags: Iterable[str] = (),
    limit: int = 256,
) -> dict[str, object]:
    """Return only explicitly admissible candidates; never choose a fallback."""

    return find_admissible_blueprint_nodes(
        registry,
        execution_context=execution_context,
        available_host_capabilities=available_host_capabilities,
        search=search,
        spec_ids=spec_ids,
        categories=categories,
        capabilities=capabilities,
        role_tags=role_tags,
        limit=limit,
    )
