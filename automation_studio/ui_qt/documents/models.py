from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from automation_studio.blueprint_v2 import BlueprintV2Project
from automation_studio.hierarchical_authoring_compile import (
    BlueprintAuthoringCompileState,
    BlueprintAuthoringRevision,
)
from automation_studio.workspace_project import (
    AutomationStudioWorkspace,
    WorkspaceRevisionMetadata,
    load_workspace,
    require_valid_workspace,
    save_workspace_atomic,
)


@dataclass(slots=True)
class CanvasViewState:
    """Editor-only view state for one Blueprint document.

    This state deliberately stays outside Blueprint v2.  Node positions belong
    to the project; zoom, viewport centre and transient selection belong to the
    workspace session.
    """

    scale: float = 1.0
    center_x: float = 0.0
    center_y: float = 0.0
    selected_node_ids: list[str] = field(default_factory=list)
    selected_instance_ids: list[str] = field(default_factory=list)
    selected_edge_ids: list[str] = field(default_factory=list)
    selected_group_id: str = ""
    expanded_instance_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = {
            "scale": float(self.scale),
            "center_x": float(self.center_x),
            "center_y": float(self.center_y),
            "selected_node_ids": list(self.selected_node_ids),
            "selected_edge_ids": list(self.selected_edge_ids),
            "selected_group_id": str(self.selected_group_id or ""),
        }
        if self.selected_instance_ids:
            data["selected_instance_ids"] = list(self.selected_instance_ids)
        if self.expanded_instance_ids:
            data["expanded_instance_ids"] = list(self.expanded_instance_ids)
        return data

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "CanvasViewState":
        data = dict(payload or {})
        return cls(
            scale=float(data.get("scale", 1.0) or 1.0),
            center_x=float(data.get("center_x", 0.0) or 0.0),
            center_y=float(data.get("center_y", 0.0) or 0.0),
            selected_node_ids=[str(item) for item in data.get("selected_node_ids", []) or []],
            selected_instance_ids=[str(item) for item in data.get("selected_instance_ids", []) or []],
            selected_edge_ids=[str(item) for item in data.get("selected_edge_ids", []) or []],
            selected_group_id=str(data.get("selected_group_id", "") or ""),
            expanded_instance_ids=[str(item) for item in data.get("expanded_instance_ids", []) or []],
        )


@dataclass(slots=True)
class BlueprintDocument:
    """One editor document and all state that must not leak into another tab."""

    project: BlueprintV2Project
    project_path: Path | None = None
    dirty: bool = False
    document_id: str = field(default_factory=lambda: uuid4().hex)
    untitled_index: int = 0

    selected_node_id: str = ""
    selected_instance_id: str = ""
    selected_edge_id: str = ""
    selected_node_ids: list[str] = field(default_factory=list)
    selected_instance_ids: list[str] = field(default_factory=list)
    selected_edge_ids: list[str] = field(default_factory=list)
    selected_group_id: str = ""
    selected_resource_id: str = ""

    undo_stack: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    redo_stack: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    move_history_active: bool = False
    history_restoring: bool = False
    view_state: CanvasViewState = field(default_factory=CanvasViewState)
    last_recognition_result: Any = None
    authoring_compile: BlueprintAuthoringCompileState | None = None
    session_persistence: str = "persistent"
    session_pinned: bool = False
    opened_from_parent_document_id: str = ""
    last_disk_sha256: str = ""
    external_disk_sha256: str = ""
    ignored_disk_sha256: str = ""

    # Qt widget reference is intentionally untyped here so the document core
    # remains importable and testable without PySide6.
    canvas: Any = None

    def __post_init__(self) -> None:
        if self.authoring_compile is None:
            self.authoring_compile = BlueprintAuthoringCompileState.create(
                self.project,
                saved=self.project_path is not None and not self.dirty,
            )

    @property
    def authoring_status(self) -> str:
        assert self.authoring_compile is not None
        return self.authoring_compile.status

    @property
    def has_unsaved_semantic_change(self) -> bool:
        assert self.authoring_compile is not None
        return self.authoring_compile.has_unsaved_semantic_change

    @property
    def has_unsaved_authoring_change(self) -> bool:
        """Compare the complete authoring payload, including coordinates, to Save."""
        assert self.authoring_compile is not None
        return self.authoring_compile.has_unsaved_presentation_change

    def refresh_authoring_revision(self) -> str:
        assert self.authoring_compile is not None
        return self.authoring_compile.refresh(self.project)

    def mark_authoring_saved(self) -> None:
        assert self.authoring_compile is not None
        self.authoring_compile.mark_saved(self.project)

    def mark_authoring_compiled(
        self,
        revision: BlueprintAuthoringRevision | None = None,
    ) -> None:
        assert self.authoring_compile is not None
        self.authoring_compile.mark_compiled(revision)

    def mark_authoring_compile_error(self, message: str) -> None:
        assert self.authoring_compile is not None
        self.authoring_compile.mark_error(message)

    @property
    def display_name(self) -> str:
        if self.project_path is not None:
            return self.project_path.name
        project_name = str(getattr(self.project, "name", "") or "").strip()
        if project_name and project_name not in {"未命名蓝图", "空白蓝图"}:
            return project_name
        suffix = self.untitled_index if self.untitled_index > 0 else 1
        return f"空白蓝图 {suffix}"

    @property
    def canonical_path(self) -> str:
        if self.project_path is None:
            return ""
        return normalize_document_path(self.project_path)

    def clear_selection(self) -> None:
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_edge_id = ""
        self.selected_node_ids.clear()
        self.selected_instance_ids.clear()
        self.selected_edge_ids.clear()
        self.selected_group_id = ""
        self.selected_resource_id = ""

    def reset_history(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.move_history_active = False
        self.history_restoring = False

    @property
    def should_restore_session(self) -> bool:
        return bool(
            self.project_path is not None
            and (
                self.session_persistence == "persistent"
                or self.session_pinned
                or self.dirty
            )
        )

    def tab_title(self, *, running: bool = False) -> str:
        prefix = "▶ " if running else ""
        if self.session_persistence == "transient_dependency" and not self.session_pinned:
            prefix += "◇ "
        suffix = " *" if self.dirty else ""
        return f"{prefix}{self.display_name}{suffix}"


@dataclass(slots=True)
class RunDocumentBinding:
    """Frozen UI ownership for one RuntimePlan execution."""

    document_id: str
    project_name: str
    project_path: Path | None
    canvas: Any
    started_at_ms: int
    label: str = "运行"
    active: bool = True
    authoring_fingerprint: str = ""
    definition_fingerprints: dict[str, str] = field(default_factory=dict)
    run_id: str = ""

    @property
    def project_path_text(self) -> str:
        return str(self.project_path) if self.project_path is not None else "<内存>"


def normalize_document_path(path: str | Path) -> str:
    """Return a stable Windows-friendly identity for path de-duplication."""

    candidate = Path(str(path).replace("\\", "/")).expanduser()
    try:
        candidate = candidate.resolve(strict=False)
    except OSError:
        candidate = candidate.absolute()
    # Path.casefold keeps tests deterministic on non-Windows hosts while still
    # matching Windows' case-insensitive file identity contract.
    return str(candidate).replace("\\", "/").casefold()


@dataclass(slots=True)
class WorkspaceDocument:
    """Formal Workspace document hosted by the existing document framework.

    This object deliberately reuses DocumentManager rather than creating a
    WorkspaceDocumentManager or parallel undo/save controller.  Its payload is
    editing/navigation metadata only and never participates in RuntimePlan.
    """

    workspace: AutomationStudioWorkspace
    workspace_path: Path | None = None
    document_id: str = field(default_factory=lambda: uuid4().hex)
    untitled_index: int = 0
    undo_stack: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    redo_stack: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    history_limit: int = 50
    document_revision: int = 0
    _saved_content: dict[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        require_valid_workspace(self.workspace)
        self.document_revision = max(
            int(self.document_revision), int(self.workspace.revision)
        )
        if not self._saved_content and self.workspace_path is not None:
            self._saved_content = self._content_payload(self.workspace)

    @staticmethod
    def _content_payload(
        workspace: AutomationStudioWorkspace,
    ) -> dict[str, Any]:
        payload = deepcopy(workspace.to_dict())
        payload["revision_metadata"] = {"revision": 0}
        return payload

    @property
    def dirty(self) -> bool:
        return self._content_payload(self.workspace) != self._saved_content

    @property
    def display_name(self) -> str:
        if self.workspace_path is not None:
            return self.workspace_path.name
        name = str(self.workspace.display_name or "").strip()
        if name:
            return name
        suffix = self.untitled_index if self.untitled_index > 0 else 1
        return f"未命名工作区 {suffix}"

    @property
    def canonical_path(self) -> str:
        if self.workspace_path is None:
            return ""
        return normalize_document_path(self.workspace_path)

    def tab_title(self) -> str:
        return f"{self.display_name}{' *' if self.dirty else ''}"

    def apply_command(
        self,
        label: str,
        transform: Callable[[AutomationStudioWorkspace], AutomationStudioWorkspace],
    ) -> bool:
        before = deepcopy(self.workspace.to_dict())
        candidate = require_valid_workspace(transform(self.workspace))
        if self._content_payload(candidate) == self._content_payload(self.workspace):
            return False
        self.undo_stack.append((str(label), before))
        if len(self.undo_stack) > int(self.history_limit):
            self.undo_stack.pop(0)
        self.redo_stack.clear()
        self.document_revision += 1
        self.workspace = replace(
            candidate,
            revision_metadata=WorkspaceRevisionMetadata(
                revision=self.document_revision
            ),
        )
        require_valid_workspace(self.workspace)
        return True

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        label, snapshot = self.undo_stack.pop()
        self.redo_stack.append((label, deepcopy(self.workspace.to_dict())))
        restored = AutomationStudioWorkspace.from_dict(deepcopy(snapshot))
        self.document_revision += 1
        self.workspace = replace(
            restored,
            revision_metadata=WorkspaceRevisionMetadata(
                revision=self.document_revision
            ),
        )
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        label, snapshot = self.redo_stack.pop()
        self.undo_stack.append((label, deepcopy(self.workspace.to_dict())))
        restored = AutomationStudioWorkspace.from_dict(deepcopy(snapshot))
        self.document_revision += 1
        self.workspace = replace(
            restored,
            revision_metadata=WorkspaceRevisionMetadata(
                revision=self.document_revision
            ),
        )
        return True

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path is not None else self.workspace_path
        if target is None:
            raise ValueError("workspace path is required")
        save_workspace_atomic(self.workspace, target)
        self.workspace_path = target
        self._saved_content = self._content_payload(self.workspace)
        return target

    @classmethod
    def load(cls, path: str | Path) -> "WorkspaceDocument":
        source = Path(path)
        workspace = load_workspace(source)
        return cls(
            workspace=workspace,
            workspace_path=source,
            document_revision=workspace.revision,
        )

    def reset_history(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
