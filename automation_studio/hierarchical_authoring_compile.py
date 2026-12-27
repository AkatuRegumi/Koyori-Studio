from __future__ import annotations

"""Editor-only hierarchical Blueprint authoring and compile state.

This module deliberately owns no Qt widgets, RuntimePlan execution, Runner, or
saved Blueprint schema.  It provides deterministic fingerprints and an index of
*open* Blueprint documents so the editor can refresh ancestor projections and
report saved-only compile state without creating a second execution truth.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Iterable, Mapping, Protocol

from automation_studio.blueprint_v2 import BlueprintV2Project

AUTHORING_UNKNOWN = "UNKNOWN"
AUTHORING_DIRTY = "DIRTY"
AUTHORING_COMPILED = "COMPILED"
AUTHORING_DEPENDENCY_STALE = "DEPENDENCY_STALE"
AUTHORING_INTERFACE_STALE = "INTERFACE_STALE"
AUTHORING_ERROR = "ERROR"
AUTHORING_STATUSES = (
    AUTHORING_UNKNOWN,
    AUTHORING_DIRTY,
    AUTHORING_COMPILED,
    AUTHORING_DEPENDENCY_STALE,
    AUTHORING_INTERFACE_STALE,
    AUTHORING_ERROR,
)

CHANGE_NONE = "none"
CHANGE_PRESENTATION = "presentation"
CHANGE_SEMANTIC = "semantic"
CHANGE_INTERFACE = "interface"


def normalize_blueprint_path(path: str | Path | None) -> str:
    if path is None:
        return ""
    candidate = Path(str(path).replace("\\", "/")).expanduser()
    try:
        candidate = candidate.resolve(strict=False)
    except OSError:
        candidate = candidate.absolute()
    return str(candidate).replace("\\", "/").casefold()


def _stable_hash(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + sha256(encoded).hexdigest()


def _semantic_payload(project: BlueprintV2Project) -> dict[str, object]:
    """Return the saved execution-facing shape without editor coordinates.

    V4.314 only needs one strict distinction: moving objects is presentation-only.
    Other uncertain fields remain semantic on purpose so the editor fails closed
    rather than accidentally treating a runtime-relevant edit as cosmetic.
    """

    payload = deepcopy(project.to_dict())
    payload.pop("groups", None)
    for key in (
        "project_spatial_layout_schema",
        "project_spatial_layout_schema_version",
        "project_spatial_layout",
    ):
        payload.pop(key, None)
    for node in payload.get("nodes", []) or []:
        if isinstance(node, dict):
            node.pop("position", None)
    for edge in payload.get("edges", []) or []:
        if isinstance(edge, dict):
            edge.pop("ui", None)
    for instance in payload.get("subblueprint_instances", []) or []:
        if isinstance(instance, dict):
            instance.pop("position", None)
            instance.pop("inline_detail_offset", None)
    return payload


def _interface_payload(project: BlueprintV2Project) -> object:
    interface = project.blueprint_interface
    return interface.to_dict() if interface is not None else None


@dataclass(frozen=True, slots=True)
class BlueprintAuthoringRevision:
    presentation_fingerprint: str
    semantic_fingerprint: str
    interface_fingerprint: str

    @classmethod
    def capture(cls, project: BlueprintV2Project) -> "BlueprintAuthoringRevision":
        return cls(
            presentation_fingerprint=_stable_hash(project.to_dict()),
            semantic_fingerprint=_stable_hash(_semantic_payload(project)),
            interface_fingerprint=_stable_hash(_interface_payload(project)),
        )

    def semantic_matches(self, other: "BlueprintAuthoringRevision | None") -> bool:
        return bool(
            other is not None
            and self.semantic_fingerprint == other.semantic_fingerprint
            and self.interface_fingerprint == other.interface_fingerprint
        )


def classify_authoring_change(
    previous: BlueprintAuthoringRevision | None,
    current: BlueprintAuthoringRevision,
) -> str:
    if previous is None:
        return CHANGE_SEMANTIC
    if previous.interface_fingerprint != current.interface_fingerprint:
        return CHANGE_INTERFACE
    if previous.semantic_fingerprint != current.semantic_fingerprint:
        return CHANGE_SEMANTIC
    if previous.presentation_fingerprint != current.presentation_fingerprint:
        return CHANGE_PRESENTATION
    return CHANGE_NONE


@dataclass(slots=True)
class BlueprintAuthoringCompileState:
    current_revision: BlueprintAuthoringRevision
    saved_revision: BlueprintAuthoringRevision | None = None
    compiled_revision: BlueprintAuthoringRevision | None = None
    dependency_stale_sources: set[str] = field(default_factory=set)
    interface_stale_sources: set[str] = field(default_factory=set)
    error_message: str = ""

    @classmethod
    def create(
        cls,
        project: BlueprintV2Project,
        *,
        saved: bool,
    ) -> "BlueprintAuthoringCompileState":
        revision = BlueprintAuthoringRevision.capture(project)
        return cls(
            current_revision=revision,
            saved_revision=revision if saved else None,
        )

    @property
    def has_unsaved_semantic_change(self) -> bool:
        return not self.current_revision.semantic_matches(self.saved_revision)

    @property
    def has_unsaved_presentation_change(self) -> bool:
        return bool(
            self.saved_revision is None
            or self.current_revision.presentation_fingerprint
            != self.saved_revision.presentation_fingerprint
        )

    @property
    def status(self) -> str:
        if self.error_message:
            return AUTHORING_ERROR
        if self.interface_stale_sources:
            return AUTHORING_INTERFACE_STALE
        if self.has_unsaved_semantic_change:
            return AUTHORING_DIRTY
        if self.dependency_stale_sources:
            return AUTHORING_DEPENDENCY_STALE
        if self.current_revision.semantic_matches(self.compiled_revision):
            return AUTHORING_COMPILED
        return AUTHORING_UNKNOWN

    def refresh(self, project: BlueprintV2Project) -> str:
        previous = self.current_revision
        current = BlueprintAuthoringRevision.capture(project)
        self.current_revision = current
        if classify_authoring_change(previous, current) != CHANGE_NONE:
            self.error_message = ""
        return classify_authoring_change(previous, current)

    def mark_saved(self, project: BlueprintV2Project) -> None:
        revision = BlueprintAuthoringRevision.capture(project)
        self.current_revision = revision
        self.saved_revision = revision
        self.error_message = ""

    def mark_compiled(
        self,
        revision: BlueprintAuthoringRevision | None = None,
    ) -> None:
        compiled = revision or self.saved_revision or self.current_revision
        self.compiled_revision = compiled
        self.error_message = ""
        self.dependency_stale_sources.clear()
        self.interface_stale_sources.clear()

    def mark_error(self, message: str) -> None:
        self.error_message = str(message or "compile failed")

    def mark_dependency_stale(self, source_document_id: str) -> None:
        source = str(source_document_id or "").strip()
        if source:
            self.dependency_stale_sources.add(source)

    def mark_interface_stale(self, source_document_id: str) -> None:
        source = str(source_document_id or "").strip()
        if source:
            self.interface_stale_sources.add(source)

    def clear_stale_source(self, source_document_id: str) -> None:
        source = str(source_document_id or "").strip()
        self.dependency_stale_sources.discard(source)
        self.interface_stale_sources.discard(source)


class _OpenBlueprintDocument(Protocol):
    document_id: str
    project: BlueprintV2Project
    project_path: Path | None


@dataclass(frozen=True, slots=True)
class OpenBlueprintDependencyEdge:
    parent_document_id: str
    parent_instance_id: str
    child_document_id: str
    parent_path: Path
    child_path: Path


class OpenBlueprintDependencyIndex:
    """Exact open-document parent/child graph.

    Multiple parents and repeated instances are preserved as separate edges.  The
    index never selects a magical "first parent" as structural truth.
    """

    def __init__(self) -> None:
        self._documents: dict[str, _OpenBlueprintDocument] = {}
        self._by_path: dict[str, str] = {}
        self._children: dict[str, list[OpenBlueprintDependencyEdge]] = {}
        self._parents: dict[str, list[OpenBlueprintDependencyEdge]] = {}

    @property
    def document_ids(self) -> tuple[str, ...]:
        return tuple(self._documents)

    def rebuild(self, documents: Iterable[_OpenBlueprintDocument]) -> None:
        self._documents = {
            str(document.document_id): document
            for document in documents
            if str(getattr(document, "document_id", "") or "")
        }
        self._by_path = {
            normalize_blueprint_path(document.project_path): document_id
            for document_id, document in self._documents.items()
            if document.project_path is not None
        }
        self._children = {document_id: [] for document_id in self._documents}
        self._parents = {document_id: [] for document_id in self._documents}

        for parent_id, document in self._documents.items():
            parent_path = document.project_path
            if parent_path is None:
                continue
            refs = {
                str(ref.id or ""): ref
                for ref in document.project.subblueprints
                if str(ref.id or "")
            }
            for instance in document.project.subblueprint_instances:
                ref = refs.get(str(instance.definition_ref or ""))
                if ref is None or not bool(ref.enabled):
                    continue
                child_path = (
                    Path(parent_path).parent / str(ref.path or "").replace("\\", "/")
                ).resolve(strict=False)
                child_id = self._by_path.get(normalize_blueprint_path(child_path))
                if not child_id:
                    continue
                edge = OpenBlueprintDependencyEdge(
                    parent_document_id=parent_id,
                    parent_instance_id=str(instance.instance_id or ""),
                    child_document_id=child_id,
                    parent_path=Path(parent_path).resolve(strict=False),
                    child_path=child_path,
                )
                self._children[parent_id].append(edge)
                self._parents[child_id].append(edge)

        for mapping in (self._children, self._parents):
            for edges in mapping.values():
                edges.sort(
                    key=lambda edge: (
                        edge.parent_document_id,
                        edge.parent_instance_id,
                        edge.child_document_id,
                    )
                )

    def document(self, document_id: str) -> _OpenBlueprintDocument | None:
        return self._documents.get(str(document_id or ""))

    def children_of(self, parent_document_id: str) -> tuple[OpenBlueprintDependencyEdge, ...]:
        return tuple(self._children.get(str(parent_document_id or ""), ()))

    def parents_of(self, child_document_id: str) -> tuple[OpenBlueprintDependencyEdge, ...]:
        return tuple(self._parents.get(str(child_document_id or ""), ()))

    def ancestor_document_ids(self, document_id: str) -> tuple[str, ...]:
        start = str(document_id or "")
        seen: set[str] = set()
        queue = [start]
        while queue:
            current = queue.pop(0)
            for edge in self.parents_of(current):
                parent = edge.parent_document_id
                if parent not in seen and parent != start:
                    seen.add(parent)
                    queue.append(parent)
        return tuple(sorted(seen))

    def descendant_document_ids(self, document_id: str) -> tuple[str, ...]:
        start = str(document_id or "")
        seen: set[str] = set()
        queue = [start]
        while queue:
            current = queue.pop(0)
            for edge in self.children_of(current):
                child = edge.child_document_id
                if child not in seen and child != start:
                    seen.add(child)
                    queue.append(child)
        return tuple(sorted(seen))

    def root_document_ids(self, document_id: str) -> tuple[str, ...]:
        start = str(document_id or "")
        if start not in self._documents:
            return ()
        ancestors = set(self.ancestor_document_ids(start)) | {start}
        roots = [
            item
            for item in ancestors
            if not any(
                edge.parent_document_id in ancestors
                for edge in self.parents_of(item)
            )
        ]
        return tuple(sorted(roots or [start]))

    def leaf_first_document_ids(self, root_document_id: str) -> tuple[str, ...]:
        root = str(root_document_id or "")
        order: list[str] = []
        permanent: set[str] = set()
        active: set[str] = set()

        def visit(document_id: str) -> None:
            if document_id in permanent:
                return
            if document_id in active:
                # The canonical compiler remains the fail-closed cycle authority.
                return
            active.add(document_id)
            for edge in self.children_of(document_id):
                visit(edge.child_document_id)
            active.discard(document_id)
            permanent.add(document_id)
            order.append(document_id)

        if root in self._documents:
            visit(root)
        return tuple(order)

    def open_definition_overrides(self) -> dict[str, BlueprintV2Project]:
        return {
            normalize_blueprint_path(document.project_path): document.project
            for document in self._documents.values()
            if document.project_path is not None
        }


__all__ = [
    "AUTHORING_UNKNOWN",
    "AUTHORING_DIRTY",
    "AUTHORING_COMPILED",
    "AUTHORING_DEPENDENCY_STALE",
    "AUTHORING_INTERFACE_STALE",
    "AUTHORING_ERROR",
    "AUTHORING_STATUSES",
    "CHANGE_NONE",
    "CHANGE_PRESENTATION",
    "CHANGE_SEMANTIC",
    "CHANGE_INTERFACE",
    "BlueprintAuthoringRevision",
    "BlueprintAuthoringCompileState",
    "OpenBlueprintDependencyEdge",
    "OpenBlueprintDependencyIndex",
    "classify_authoring_change",
    "normalize_blueprint_path",
]
