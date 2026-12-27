from __future__ import annotations

from pathlib import Path
from typing import Iterable

from automation_studio.blueprint_v2 import BlueprintV2Project
from automation_studio.project_editing_identity import (
    duplicate_project_with_new_identity,
    materialize_project_editing_identity,
)
from automation_studio.workspace_project import AutomationStudioWorkspace

from .models import BlueprintDocument, WorkspaceDocument, normalize_document_path

ManagedDocument = BlueprintDocument | WorkspaceDocument


class DocumentManager:
    """Pure document lifecycle service shared by Blueprint and Workspace docs.

    Blueprint tabs and Workspace documents share one manager and path de-duplication
    boundary, but they do not share an active-editor identity.  The existing Qt
    Blueprint editor consumes ``active_document_id`` / ``active_document`` while
    Workspace authoring consumes ``active_workspace_document_id`` /
    ``active_workspace_document``.  Activating one kind never replaces the active
    identity of the other kind.
    """

    def __init__(self) -> None:
        self._documents: list[ManagedDocument] = []
        self._active_blueprint_document_id: str = ""
        self._active_workspace_document_id: str = ""
        self._active_any_document_id: str = ""
        self._untitled_counter: int = 0
        self._untitled_workspace_counter: int = 0

    @property
    def documents(self) -> tuple[BlueprintDocument, ...]:
        """Blueprint-only projection used by the tabbed editor."""

        return tuple(
            item for item in self._documents if isinstance(item, BlueprintDocument)
        )

    @property
    def workspace_documents(self) -> tuple[WorkspaceDocument, ...]:
        return tuple(
            item for item in self._documents if isinstance(item, WorkspaceDocument)
        )

    @property
    def all_documents(self) -> tuple[ManagedDocument, ...]:
        return tuple(self._documents)

    @property
    def all_document_count(self) -> int:
        return len(self._documents)

    @property
    def active_any_document(self) -> ManagedDocument:
        document = self.get(self._active_any_document_id)
        if document is None:
            document = self.get(self._active_blueprint_document_id)
        if document is None:
            document = self.get(self._active_workspace_document_id)
        if document is None:
            raise RuntimeError("DocumentManager has no active document")
        return document

    @property
    def active_document(self) -> BlueprintDocument:
        document = self.get_blueprint(self._active_blueprint_document_id)
        if document is None:
            raise RuntimeError("DocumentManager has no active BlueprintDocument")
        return document

    @property
    def active_workspace_document(self) -> WorkspaceDocument:
        document = self.get_workspace(self._active_workspace_document_id)
        if document is None:
            raise RuntimeError("DocumentManager has no active WorkspaceDocument")
        return document

    @property
    def active_document_id(self) -> str:
        """Backwards-compatible active Blueprint tab identity."""

        return self._active_blueprint_document_id

    @property
    def active_blueprint_document_id(self) -> str:
        return self._active_blueprint_document_id

    @property
    def active_workspace_document_id(self) -> str:
        return self._active_workspace_document_id

    def __len__(self) -> int:
        """Return the Blueprint tab count, preserving the pre-Workspace contract."""

        return len(self.documents)

    def get(self, document_id: str) -> ManagedDocument | None:
        target = str(document_id or "")
        return next(
            (document for document in self._documents if document.document_id == target),
            None,
        )

    def get_blueprint(self, document_id: str) -> BlueprintDocument | None:
        document = self.get(document_id)
        return document if isinstance(document, BlueprintDocument) else None

    def get_workspace(self, document_id: str) -> WorkspaceDocument | None:
        document = self.get(document_id)
        return document if isinstance(document, WorkspaceDocument) else None

    def index_of(self, document_id: str) -> int:
        target = str(document_id or "")
        for index, document in enumerate(self._documents):
            if document.document_id == target:
                return index
        return -1

    def find_by_path(self, path: str | Path) -> BlueprintDocument | None:
        """Backwards-compatible Blueprint path lookup."""

        identity = normalize_document_path(path)
        return next(
            (
                document
                for document in self.documents
                if document.canonical_path == identity
            ),
            None,
        )

    def find_workspace_by_path(self, path: str | Path) -> WorkspaceDocument | None:
        identity = normalize_document_path(path)
        return next(
            (
                document
                for document in self.workspace_documents
                if document.canonical_path == identity
            ),
            None,
        )

    def find_any_by_path(self, path: str | Path) -> ManagedDocument | None:
        identity = normalize_document_path(path)
        return next(
            (
                document
                for document in self._documents
                if document.canonical_path == identity
            ),
            None,
        )

    def add_document(
        self,
        project: BlueprintV2Project,
        *,
        project_path: Path | None = None,
        dirty: bool = False,
        activate: bool = True,
    ) -> BlueprintDocument:
        if project_path is not None:
            existing = self.find_any_by_path(project_path)
            if existing is not None:
                if not isinstance(existing, BlueprintDocument):
                    raise ValueError(
                        f"path is already open as WorkspaceDocument: {project_path}"
                    )
                if activate:
                    self.activate(existing.document_id)
                return existing
        else:
            # An in-memory document is a newly created logical project, not a
            # legacy file migration.  Materialize its identity before any
            # Workspace projection observes it, without changing dirty state.
            materialize_project_editing_identity(project)
        self._untitled_counter += 1
        document = BlueprintDocument(
            project=project,
            project_path=Path(project_path) if project_path is not None else None,
            dirty=bool(dirty),
            untitled_index=self._untitled_counter,
        )
        self._documents.append(document)
        if activate or not self._active_blueprint_document_id:
            self._active_blueprint_document_id = document.document_id
        if activate or not self._active_any_document_id:
            self._active_any_document_id = document.document_id
        return document

    def add_workspace_document(
        self,
        workspace: AutomationStudioWorkspace,
        *,
        workspace_path: Path | None = None,
        activate: bool = True,
    ) -> WorkspaceDocument:
        if workspace_path is not None:
            existing = self.find_any_by_path(workspace_path)
            if existing is not None:
                if not isinstance(existing, WorkspaceDocument):
                    raise ValueError(
                        f"path is already open as BlueprintDocument: {workspace_path}"
                    )
                if activate:
                    self.activate(existing.document_id)
                return existing
        self._untitled_workspace_counter += 1
        document = WorkspaceDocument(
            workspace=workspace,
            workspace_path=(Path(workspace_path) if workspace_path is not None else None),
            untitled_index=self._untitled_workspace_counter,
        )
        self._documents.append(document)
        if activate or not self._active_workspace_document_id:
            self._active_workspace_document_id = document.document_id
        if activate or not self._active_any_document_id:
            self._active_any_document_id = document.document_id
        return document

    def duplicate_blueprint_document(
        self,
        document_id: str,
        *,
        project_path: Path | None = None,
        uid_factory=None,
        activate: bool = True,
    ) -> BlueprintDocument:
        source = self.get_blueprint(document_id)
        if source is None:
            raise KeyError(f"unknown Blueprint document_id: {document_id}")
        kwargs = {}
        if uid_factory is not None:
            kwargs["uid_factory"] = uid_factory
        clone = duplicate_project_with_new_identity(source.project, **kwargs)
        return self.add_document(
            clone,
            project_path=project_path,
            dirty=project_path is None,
            activate=activate,
        )

    def activate(self, document_id: str) -> ManagedDocument:
        document = self.get(document_id)
        if document is None:
            raise KeyError(f"unknown document_id: {document_id}")
        if isinstance(document, BlueprintDocument):
            self._active_blueprint_document_id = document.document_id
        else:
            self._active_workspace_document_id = document.document_id
        self._active_any_document_id = document.document_id
        return document

    def set_path(self, document_id: str, path: str | Path | None) -> BlueprintDocument:
        document = self.get_blueprint(document_id)
        if document is None:
            raise KeyError(f"unknown Blueprint document_id: {document_id}")
        if path is not None:
            duplicate = self.find_any_by_path(path)
            if duplicate is not None and duplicate.document_id != document.document_id:
                raise ValueError(f"document path is already open: {path}")
            document.project_path = Path(path)
        else:
            document.project_path = None
        return document

    def set_workspace_path(
        self,
        document_id: str,
        path: str | Path | None,
    ) -> WorkspaceDocument:
        document = self.get_workspace(document_id)
        if document is None:
            raise KeyError(f"unknown Workspace document_id: {document_id}")
        if path is not None:
            duplicate = self.find_any_by_path(path)
            if duplicate is not None and duplicate.document_id != document.document_id:
                raise ValueError(f"document path is already open: {path}")
            document.workspace_path = Path(path)
        else:
            document.workspace_path = None
        return document

    @staticmethod
    def _replacement_id(
        documents_before: tuple[ManagedDocument, ...],
        closed_document_id: str,
        documents_after: tuple[ManagedDocument, ...],
    ) -> str:
        if not documents_after:
            return ""
        previous_ids = [item.document_id for item in documents_before]
        try:
            closed_index = previous_ids.index(closed_document_id)
        except ValueError:
            closed_index = len(documents_after)
        replacement_index = min(closed_index, len(documents_after) - 1)
        return documents_after[replacement_index].document_id

    def close(self, document_id: str) -> ManagedDocument:
        index = self.index_of(document_id)
        if index < 0:
            raise KeyError(f"unknown document_id: {document_id}")
        document = self._documents[index]
        blueprint_before = self.documents
        workspace_before = self.workspace_documents
        self._documents.pop(index)

        if isinstance(document, BlueprintDocument):
            if self._active_blueprint_document_id == document.document_id:
                self._active_blueprint_document_id = self._replacement_id(
                    blueprint_before,
                    document.document_id,
                    self.documents,
                )
        else:
            if self._active_workspace_document_id == document.document_id:
                self._active_workspace_document_id = self._replacement_id(
                    workspace_before,
                    document.document_id,
                    self.workspace_documents,
                )

        if self._active_any_document_id == document.document_id:
            same_kind_id = (
                self._active_blueprint_document_id
                if isinstance(document, BlueprintDocument)
                else self._active_workspace_document_id
            )
            other_kind_id = (
                self._active_workspace_document_id
                if isinstance(document, BlueprintDocument)
                else self._active_blueprint_document_id
            )
            self._active_any_document_id = same_kind_id or other_kind_id
        return document

    def reorder(self, document_ids: Iterable[str]) -> None:
        """Reorder Blueprint tabs while preserving Workspace document storage."""

        requested = [str(item) for item in document_ids]
        blueprint_ids = {document.document_id for document in self.documents}
        if len(requested) != len(set(requested)) or set(requested) != blueprint_ids:
            raise ValueError("reorder requires every open Blueprint document exactly once")
        lookup = {document.document_id: document for document in self.documents}
        ordered_blueprints = iter(lookup[document_id] for document_id in requested)
        self._documents = [
            next(ordered_blueprints)
            if isinstance(document, BlueprintDocument)
            else document
            for document in self._documents
        ]

    def session_entries(self) -> list[dict[str, object]]:
        return [
            {
                "path": str(document.project_path),
                "session_persistence": str(document.session_persistence),
                "session_pinned": bool(document.session_pinned),
                "opened_from_parent_document_id": str(document.opened_from_parent_document_id),
            }
            for document in self.documents
            if document.should_restore_session
        ]

    def saved_paths(self) -> list[str]:
        return [str(item["path"]) for item in self.session_entries()]

    def saved_workspace_paths(self) -> list[str]:
        return [
            str(document.workspace_path)
            for document in self.workspace_documents
            if document.workspace_path is not None
        ]
