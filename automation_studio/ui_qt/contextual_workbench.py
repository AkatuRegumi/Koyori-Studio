from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Iterable

from automation_studio.project_module_authoring import (
    EDITOR_TARGET_BLUEPRINT,
    EDITOR_TARGET_PROJECT_DIAGNOSTICS,
    EDITOR_TARGET_RESOURCES,
    EDITOR_TARGET_RUNTIME_DEBUG,
    EDITOR_TARGET_WATCHERS,
    project_module_id_for_node,
)

from .documents.models import BlueprintDocument, normalize_document_path
from .project_navigation import ModuleEntryViewModel, ProjectSpaceViewModel


CONTEXTUAL_WORKBENCH_COMPOSITION_SCHEMA = (
    "automation_studio_contextual_workbench_target_v1"
)
CONTEXTUAL_WORKBENCH_COMPOSITION_CONTRACT = (
    "one_atomic_contextual_target_scene_dominant_composition_v0_1"
)


class ContextualTargetAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"


class ContextualSurfaceKind(str, Enum):
    NONE = "NONE"
    PROVIDER = "PROVIDER"
    BLUEPRINT = "BLUEPRINT"
    WATCHERS = "WATCHERS"
    RESOURCES = "RESOURCES"
    RUNTIME_DEBUG = "RUNTIME_DEBUG"
    PROJECT_DIAGNOSTICS = "PROJECT_DIAGNOSTICS"
    INSPECTOR = "INSPECTOR"
    UNAVAILABLE = "UNAVAILABLE"


_PROVIDER_BY_EDITOR_TARGET = {
    EDITOR_TARGET_WATCHERS: (ContextualSurfaceKind.WATCHERS, "global_watcher"),
    EDITOR_TARGET_RESOURCES: (ContextualSurfaceKind.RESOURCES, "resources"),
    EDITOR_TARGET_RUNTIME_DEBUG: (ContextualSurfaceKind.RUNTIME_DEBUG, "runtime_debug"),
    EDITOR_TARGET_PROJECT_DIAGNOSTICS: (
        ContextualSurfaceKind.PROJECT_DIAGNOSTICS,
        "project_diagnostics",
    ),
}


@dataclass(frozen=True, slots=True)
class ContextualWorkbenchTarget:
    schema: str
    contract: str
    revision: int
    project_id: str
    source_document_id: str
    module_id: str
    editor_target: str
    surface_kind: ContextualSurfaceKind
    provider_key: str
    title: str
    subtitle: str
    identity_label: str
    availability: ContextualTargetAvailability
    diagnostic_code: str = ""
    target_document_id: str = ""
    target_blueprint_path: str = ""
    blueprint_ref: str = ""
    associated_node_ids: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        return self.availability is ContextualTargetAvailability.AVAILABLE

    @property
    def exposes_existing_blueprint(self) -> bool:
        return self.available and self.surface_kind is ContextualSurfaceKind.BLUEPRINT


class ContextualWorkbenchTargetStore:
    """Single immutable contextual-target truth for the product shell.

    The store owns presentation identity only.  It does not activate documents,
    select Blueprint nodes, open providers or participate in Runtime execution.
    """

    def __init__(self) -> None:
        self._revision = 0
        self._target = empty_contextual_target()

    def snapshot(self) -> ContextualWorkbenchTarget:
        return self._target

    def publish(self, target: ContextualWorkbenchTarget) -> ContextualWorkbenchTarget:
        if not isinstance(target, ContextualWorkbenchTarget):
            raise TypeError("target must be ContextualWorkbenchTarget")
        self._revision += 1
        self._target = replace(target, revision=self._revision)
        return self._target

    def clear(self) -> ContextualWorkbenchTarget:
        return self.publish(empty_contextual_target())


def empty_contextual_target() -> ContextualWorkbenchTarget:
    return ContextualWorkbenchTarget(
        schema=CONTEXTUAL_WORKBENCH_COMPOSITION_SCHEMA,
        contract=CONTEXTUAL_WORKBENCH_COMPOSITION_CONTRACT,
        revision=0,
        project_id="",
        source_document_id="",
        module_id="",
        editor_target="",
        surface_kind=ContextualSurfaceKind.NONE,
        provider_key="",
        title="",
        subtitle="",
        identity_label="",
        availability=ContextualTargetAvailability.UNAVAILABLE,
        diagnostic_code="NO_CONTEXTUAL_TARGET",
    )


def resolve_blueprint_ref_path(
    source_document: BlueprintDocument,
    blueprint_ref: str,
) -> Path | None:
    reference = str(blueprint_ref or "").strip()
    if not reference:
        return source_document.project_path
    candidate = Path(reference)
    if not candidate.is_absolute():
        if source_document.project_path is None:
            return None
        candidate = source_document.project_path.parent / candidate
    try:
        return candidate.resolve(strict=False)
    except OSError:
        return candidate.absolute()


def _document_by_id(
    documents: Iterable[BlueprintDocument],
    document_id: str,
) -> BlueprintDocument | None:
    target = str(document_id or "")
    return next((item for item in documents if item.document_id == target), None)


def _document_by_path(
    documents: Iterable[BlueprintDocument],
    path: Path,
) -> BlueprintDocument | None:
    identity = normalize_document_path(path)
    return next((item for item in documents if item.canonical_path == identity), None)


def _associated_node_ids(
    document: BlueprintDocument,
    module: ModuleEntryViewModel,
) -> tuple[str, ...]:
    stable_module_id = module.identity.module_id.partition(":")[2]
    if not stable_module_id:
        stable_module_id = module.identity.module_id
    return tuple(
        sorted(
            str(node.id)
            for node in tuple(getattr(document.project, "nodes", ()) or ())
            if project_module_id_for_node(node) == stable_module_id
        )
    )


def build_contextual_workbench_target(
    project: ProjectSpaceViewModel,
    module: ModuleEntryViewModel,
    documents: Iterable[BlueprintDocument],
) -> ContextualWorkbenchTarget:
    """Resolve one module entry to one exact presentation target.

    A non-empty blueprint_ref is never allowed to fall back to the active or
    source Blueprint.  Blueprint surfaces are admitted only when the exact
    document and at least one explicit saved module_id association exist.
    """

    rows = tuple(documents)
    source_document = _document_by_id(rows, project.identity.document_id)
    base = dict(
        schema=CONTEXTUAL_WORKBENCH_COMPOSITION_SCHEMA,
        contract=CONTEXTUAL_WORKBENCH_COMPOSITION_CONTRACT,
        revision=0,
        project_id=project.identity.project_id,
        source_document_id=project.identity.document_id,
        module_id=module.identity.module_id,
        editor_target=module.editor_target,
        title=f"{project.identity.display_name} / {module.label}",
        subtitle=module.editor_label,
        identity_label=(
            f"project={project.identity.project_id} · module={module.identity.module_id}"
        ),
        blueprint_ref=module.identity.blueprint_ref,
    )
    if source_document is None:
        return ContextualWorkbenchTarget(
            **base,
            surface_kind=ContextualSurfaceKind.UNAVAILABLE,
            provider_key="",
            availability=ContextualTargetAvailability.UNAVAILABLE,
            diagnostic_code="SOURCE_BLUEPRINT_DOCUMENT_NOT_AVAILABLE",
        )

    if module.editor_target == EDITOR_TARGET_BLUEPRINT:
        reference_path = resolve_blueprint_ref_path(
            source_document, module.identity.blueprint_ref
        )
        if reference_path is None:
            return ContextualWorkbenchTarget(
                **base,
                surface_kind=ContextualSurfaceKind.UNAVAILABLE,
                provider_key="",
                availability=ContextualTargetAvailability.UNAVAILABLE,
                diagnostic_code="BLUEPRINT_REF_BASE_NOT_AVAILABLE",
            )
        target_document = (
            source_document
            if not module.identity.blueprint_ref
            else _document_by_path(rows, reference_path)
        )
        if target_document is None:
            return ContextualWorkbenchTarget(
                **base,
                surface_kind=ContextualSurfaceKind.UNAVAILABLE,
                provider_key="",
                availability=ContextualTargetAvailability.UNAVAILABLE,
                diagnostic_code="BLUEPRINT_REF_NOT_OPEN",
                target_blueprint_path=str(reference_path),
            )
        node_ids = _associated_node_ids(target_document, module)
        if not node_ids:
            return ContextualWorkbenchTarget(
                **base,
                surface_kind=ContextualSurfaceKind.UNAVAILABLE,
                provider_key="",
                availability=ContextualTargetAvailability.UNAVAILABLE,
                diagnostic_code="MODULE_NODE_ASSOCIATION_NOT_AVAILABLE",
                target_document_id=target_document.document_id,
                target_blueprint_path=(
                    str(target_document.project_path)
                    if target_document.project_path is not None
                    else ""
                ),
            )
        return ContextualWorkbenchTarget(
            **base,
            surface_kind=ContextualSurfaceKind.BLUEPRINT,
            provider_key="",
            availability=ContextualTargetAvailability.AVAILABLE,
            target_document_id=target_document.document_id,
            target_blueprint_path=(
                str(target_document.project_path)
                if target_document.project_path is not None
                else ""
            ),
            associated_node_ids=node_ids,
        )

    provider = _PROVIDER_BY_EDITOR_TARGET.get(module.editor_target)
    if provider is None:
        return ContextualWorkbenchTarget(
            **base,
            surface_kind=ContextualSurfaceKind.UNAVAILABLE,
            provider_key="",
            availability=ContextualTargetAvailability.UNAVAILABLE,
            diagnostic_code="CONTEXTUAL_PROVIDER_NOT_AVAILABLE",
        )
    surface_kind, provider_key = provider
    return ContextualWorkbenchTarget(
        **base,
        surface_kind=surface_kind,
        provider_key=provider_key,
        availability=ContextualTargetAvailability.AVAILABLE,
        target_document_id=source_document.document_id,
        target_blueprint_path=(
            str(source_document.project_path)
            if source_document.project_path is not None
            else ""
        ),
    )


def build_module_authoring_portal_target(
    project: ProjectSpaceViewModel,
    module: ModuleEntryViewModel,
    documents: Iterable[BlueprintDocument],
) -> ContextualWorkbenchTarget:
    """Resolve the normal module-authoring Portal without inventing a node target.

    The strict contextual/L4 resolver continues to require an explicit saved
    ``module_id`` association.  Normal module authoring only needs an exact
    existing BlueprintDocument.  When that document exists but the module has no
    associated nodes yet, the existing GraphCanvas may open with an empty
    selection so the user can create the formal association there.

    This does not make L4 available and does not guess a node.
    """

    strict = build_contextual_workbench_target(project, module, documents)
    if strict.available or module.editor_target != EDITOR_TARGET_BLUEPRINT:
        return strict
    if (
        strict.diagnostic_code != "MODULE_NODE_ASSOCIATION_NOT_AVAILABLE"
        or not strict.target_document_id
    ):
        return strict
    return replace(
        strict,
        surface_kind=ContextualSurfaceKind.BLUEPRINT,
        availability=ContextualTargetAvailability.AVAILABLE,
        diagnostic_code="MODULE_NODE_ASSOCIATION_REQUIRED",
        associated_node_ids=(),
    )


__all__ = [
    "CONTEXTUAL_WORKBENCH_COMPOSITION_SCHEMA",
    "CONTEXTUAL_WORKBENCH_COMPOSITION_CONTRACT",
    "ContextualTargetAvailability",
    "ContextualSurfaceKind",
    "ContextualWorkbenchTarget",
    "ContextualWorkbenchTargetStore",
    "empty_contextual_target",
    "resolve_blueprint_ref_path",
    "build_contextual_workbench_target",
    "build_module_authoring_portal_target",
]
