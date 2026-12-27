from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterable, Mapping, Sequence
from uuid import NAMESPACE_URL, uuid4, uuid5

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.project_editing_identity import (
    has_explicit_project_editing_identity,
    materialize_project_editing_identity,
    require_project_uid,
)

WORKSPACE_SCHEMA = "automation_studio_workspace_v1"
WORKSPACE_SCHEMA_VERSION = 1
WORKSPACE_DOCUMENT_CONTRACT = (
    "formal_workspace_document_stable_membership_identity_atomic_persistence_and_history_v0_1"
)

MEMBER_STATE_AVAILABLE = "AVAILABLE"
MEMBER_STATE_MISSING = "MISSING"
WORKSPACE_MEMBER_STATES = (MEMBER_STATE_AVAILABLE, MEMBER_STATE_MISSING)

VISIBILITY_VISIBLE = "VISIBLE"
VISIBILITY_HIDDEN = "HIDDEN"
WORKSPACE_VISIBILITIES = (VISIBILITY_VISIBLE, VISIBILITY_HIDDEN)

RELATION_DECLARED_NAVIGATION_REFERENCE = "DECLARED_NAVIGATION_REFERENCE"
RELATION_DECLARED_RESOURCE_REFERENCE = "DECLARED_RESOURCE_REFERENCE"
WORKSPACE_EDITING_RELATION_KINDS = (
    RELATION_DECLARED_NAVIGATION_REFERENCE,
    RELATION_DECLARED_RESOURCE_REFERENCE,
)


class WorkspaceValidationError(ValueError):
    def __init__(self, issues: Sequence[str]) -> None:
        self.issues = tuple(str(item) for item in issues if str(item))
        super().__init__("; ".join(self.issues) or "invalid Automation Studio workspace")


class WorkspaceRelinkError(ValueError):
    pass


def _new_id() -> str:
    return uuid4().hex


def _normalize_path_text(path: str | Path) -> str:
    return str(path).replace("\\", "/")


def _require_hex_identity(value: str, code: str) -> str:
    text = str(value or "").strip().lower()
    if len(text) != 32 or any(ch not in "0123456789abcdef" for ch in text):
        raise WorkspaceValidationError((f"{code}: expected 32 lowercase hexadecimal characters",))
    return text


@dataclass(frozen=True, slots=True)
class WorkspaceRevisionMetadata:
    revision: int = 0

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "WorkspaceRevisionMetadata":
        return cls(revision=int(dict(payload or {}).get("revision", 0) or 0))

    def to_dict(self) -> dict[str, Any]:
        return {"revision": int(self.revision)}


@dataclass(frozen=True, slots=True)
class WorkspaceProjectMembership:
    workspace_project_ref_id: str
    project_uid: str
    last_known_source_path: str
    display_alias: str = ""
    member_state: str = MEMBER_STATE_AVAILABLE
    visibility: str = VISIBILITY_VISIBLE

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "WorkspaceProjectMembership":
        data = dict(payload or {})
        return cls(
            workspace_project_ref_id=str(data.get("workspace_project_ref_id", "") or "").strip().lower(),
            project_uid=str(data.get("project_uid", "") or "").strip().lower(),
            last_known_source_path=_normalize_path_text(
                str(data.get("last_known_source_path", "") or "").strip()
            ),
            display_alias=str(data.get("display_alias", "") or "").strip(),
            member_state=str(data.get("member_state", MEMBER_STATE_AVAILABLE) or MEMBER_STATE_AVAILABLE),
            visibility=str(data.get("visibility", VISIBILITY_VISIBLE) or VISIBILITY_VISIBLE),
        )

    def to_dict(self) -> dict[str, Any]:
        data = {
            "workspace_project_ref_id": self.workspace_project_ref_id,
            "project_uid": self.project_uid,
            "last_known_source_path": self.last_known_source_path,
            "member_state": self.member_state,
            "visibility": self.visibility,
        }
        if self.display_alias:
            data["display_alias"] = self.display_alias
        return data


@dataclass(frozen=True, slots=True)
class WorkspaceProjectCellPosition:
    workspace_project_ref_id: str
    x: float
    y: float

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "WorkspaceProjectCellPosition":
        data = dict(payload or {})
        return cls(
            workspace_project_ref_id=str(data.get("workspace_project_ref_id", "") or "").strip().lower(),
            x=float(data.get("x", 0.0) or 0.0),
            y=float(data.get("y", 0.0) or 0.0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_project_ref_id": self.workspace_project_ref_id,
            "x": float(self.x),
            "y": float(self.y),
        }


@dataclass(frozen=True, slots=True)
class WorkspaceDeclaredEditingRelation:
    relation_id: str
    relation_kind: str
    source_workspace_project_ref_id: str
    target_workspace_project_ref_id: str = ""
    resource_ref: str = ""
    provenance: str = "explicit_user_edit"
    runtime_semantics: bool = False
    compiled: bool = False

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "WorkspaceDeclaredEditingRelation":
        data = dict(payload or {})
        return cls(
            relation_id=str(data.get("relation_id", "") or "").strip().lower(),
            relation_kind=str(data.get("relation_kind", "") or "").strip(),
            source_workspace_project_ref_id=str(
                data.get("source_workspace_project_ref_id", "") or ""
            ).strip().lower(),
            target_workspace_project_ref_id=str(
                data.get("target_workspace_project_ref_id", "") or ""
            ).strip().lower(),
            resource_ref=str(data.get("resource_ref", "") or "").strip(),
            provenance=str(data.get("provenance", "explicit_user_edit") or "explicit_user_edit"),
            runtime_semantics=bool(data.get("runtime_semantics", False)),
            compiled=bool(data.get("compiled", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        data = {
            "relation_id": self.relation_id,
            "relation_kind": self.relation_kind,
            "source_workspace_project_ref_id": self.source_workspace_project_ref_id,
            "provenance": self.provenance,
            "runtime_semantics": False,
            "compiled": False,
        }
        if self.target_workspace_project_ref_id:
            data["target_workspace_project_ref_id"] = self.target_workspace_project_ref_id
        if self.resource_ref:
            data["resource_ref"] = self.resource_ref
        return data


@dataclass(frozen=True, slots=True)
class AutomationStudioWorkspace:
    workspace_id: str
    display_name: str
    project_memberships: tuple[WorkspaceProjectMembership, ...] = ()
    project_cell_positions: tuple[WorkspaceProjectCellPosition, ...] = ()
    declared_editing_relations: tuple[WorkspaceDeclaredEditingRelation, ...] = ()
    revision_metadata: WorkspaceRevisionMetadata = WorkspaceRevisionMetadata()
    schema: str = WORKSPACE_SCHEMA
    schema_version: int = WORKSPACE_SCHEMA_VERSION

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AutomationStudioWorkspace":
        data = dict(payload or {})
        workspace = cls(
            schema=str(data.get("schema", "") or ""),
            schema_version=int(data.get("schema_version", 0) or 0),
            workspace_id=str(data.get("workspace_id", "") or "").strip().lower(),
            display_name=str(data.get("display_name", "") or "").strip(),
            project_memberships=tuple(
                WorkspaceProjectMembership.from_dict(item)
                for item in data.get("project_memberships", []) or []
            ),
            project_cell_positions=tuple(
                WorkspaceProjectCellPosition.from_dict(item)
                for item in data.get("project_cell_positions", []) or []
            ),
            declared_editing_relations=tuple(
                WorkspaceDeclaredEditingRelation.from_dict(item)
                for item in data.get("declared_editing_relations", []) or []
            ),
            revision_metadata=WorkspaceRevisionMetadata.from_dict(
                data.get("revision_metadata")
            ),
        )
        require_valid_workspace(workspace)
        return workspace

    def to_dict(self) -> dict[str, Any]:
        require_valid_workspace(self)
        memberships = sorted(
            self.project_memberships,
            key=lambda item: item.workspace_project_ref_id,
        )
        positions = sorted(
            self.project_cell_positions,
            key=lambda item: item.workspace_project_ref_id,
        )
        relations = sorted(
            self.declared_editing_relations,
            key=lambda item: item.relation_id,
        )
        return {
            "schema": self.schema,
            "schema_version": int(self.schema_version),
            "workspace_id": self.workspace_id,
            "display_name": self.display_name,
            "project_memberships": [item.to_dict() for item in memberships],
            "project_cell_positions": [item.to_dict() for item in positions],
            "declared_editing_relations": [item.to_dict() for item in relations],
            "revision_metadata": self.revision_metadata.to_dict(),
        }

    @property
    def revision(self) -> int:
        return int(self.revision_metadata.revision)

    def membership_map(self) -> dict[str, WorkspaceProjectMembership]:
        return {item.workspace_project_ref_id: item for item in self.project_memberships}

    def position_map(self) -> dict[str, WorkspaceProjectCellPosition]:
        return {item.workspace_project_ref_id: item for item in self.project_cell_positions}


def validate_workspace(workspace: AutomationStudioWorkspace) -> tuple[str, ...]:
    issues: list[str] = []
    if workspace.schema != WORKSPACE_SCHEMA:
        issues.append(f"WORKSPACE_SCHEMA_INVALID: {workspace.schema!r}")
    if int(workspace.schema_version) != WORKSPACE_SCHEMA_VERSION:
        issues.append(f"WORKSPACE_SCHEMA_VERSION_INVALID: {workspace.schema_version!r}")
    try:
        _require_hex_identity(workspace.workspace_id, "WORKSPACE_ID_INVALID")
    except WorkspaceValidationError as exc:
        issues.extend(exc.issues)
    if not workspace.display_name or len(workspace.display_name) > 160:
        issues.append("WORKSPACE_DISPLAY_NAME_INVALID: expected 1..160 characters")
    if int(workspace.revision) < 0:
        issues.append("WORKSPACE_REVISION_INVALID: revision must be non-negative")

    membership_ids: set[str] = set()
    project_uids: set[str] = set()
    for item in workspace.project_memberships:
        try:
            ref_id = _require_hex_identity(
                item.workspace_project_ref_id,
                "WORKSPACE_PROJECT_REF_ID_INVALID",
            )
            uid = _require_hex_identity(item.project_uid, "WORKSPACE_PROJECT_UID_INVALID")
        except WorkspaceValidationError as exc:
            issues.extend(exc.issues)
            continue
        if ref_id in membership_ids:
            issues.append(f"WORKSPACE_PROJECT_REF_DUPLICATE: {ref_id}")
        membership_ids.add(ref_id)
        if uid in project_uids:
            issues.append(f"WORKSPACE_PROJECT_UID_DUPLICATE: {uid}")
        project_uids.add(uid)
        if not item.last_known_source_path:
            issues.append(f"WORKSPACE_PROJECT_PATH_MISSING: {ref_id}")
        if item.member_state not in WORKSPACE_MEMBER_STATES:
            issues.append(
                f"WORKSPACE_MEMBER_STATE_INVALID: {ref_id}={item.member_state!r}"
            )
        if item.visibility not in WORKSPACE_VISIBILITIES:
            issues.append(
                f"WORKSPACE_VISIBILITY_INVALID: {ref_id}={item.visibility!r}"
            )

    position_ids: set[str] = set()
    for item in workspace.project_cell_positions:
        ref_id = item.workspace_project_ref_id
        if ref_id in position_ids:
            issues.append(f"WORKSPACE_POSITION_DUPLICATE: {ref_id}")
        position_ids.add(ref_id)
        if ref_id not in membership_ids:
            issues.append(f"WORKSPACE_POSITION_MEMBER_MISSING: {ref_id}")

    relation_ids: set[str] = set()
    for item in workspace.declared_editing_relations:
        if item.relation_id in relation_ids:
            issues.append(f"WORKSPACE_RELATION_DUPLICATE: {item.relation_id}")
        relation_ids.add(item.relation_id)
        if item.relation_kind not in WORKSPACE_EDITING_RELATION_KINDS:
            issues.append(
                f"WORKSPACE_RELATION_KIND_INVALID: {item.relation_kind!r}"
            )
        if item.source_workspace_project_ref_id not in membership_ids:
            issues.append(
                "WORKSPACE_RELATION_SOURCE_MISSING: "
                f"{item.source_workspace_project_ref_id}"
            )
        if (
            item.target_workspace_project_ref_id
            and item.target_workspace_project_ref_id not in membership_ids
        ):
            issues.append(
                "WORKSPACE_RELATION_TARGET_MISSING: "
                f"{item.target_workspace_project_ref_id}"
            )
        if item.relation_kind == RELATION_DECLARED_NAVIGATION_REFERENCE:
            if not item.target_workspace_project_ref_id or item.resource_ref:
                issues.append(
                    f"WORKSPACE_NAVIGATION_RELATION_SHAPE_INVALID: {item.relation_id}"
                )
        if item.relation_kind == RELATION_DECLARED_RESOURCE_REFERENCE:
            if not item.resource_ref:
                issues.append(
                    f"WORKSPACE_RESOURCE_RELATION_SHAPE_INVALID: {item.relation_id}"
                )
        if item.provenance != "explicit_user_edit":
            issues.append(f"WORKSPACE_RELATION_PROVENANCE_INVALID: {item.relation_id}")
        if item.runtime_semantics or item.compiled:
            issues.append(f"WORKSPACE_RELATION_RUNTIME_SEMANTICS_FORBIDDEN: {item.relation_id}")
    return tuple(issues)


def require_valid_workspace(
    workspace: AutomationStudioWorkspace,
) -> AutomationStudioWorkspace:
    issues = validate_workspace(workspace)
    if issues:
        raise WorkspaceValidationError(issues)
    return workspace


def new_workspace(
    display_name: str,
    *,
    workspace_id_factory: Callable[[], str] = _new_id,
) -> AutomationStudioWorkspace:
    return require_valid_workspace(
        AutomationStudioWorkspace(
            workspace_id=str(workspace_id_factory()).strip().lower(),
            display_name=str(display_name or "").strip(),
        )
    )


def _replace_revision(
    workspace: AutomationStudioWorkspace,
    revision: int,
) -> AutomationStudioWorkspace:
    return replace(
        workspace,
        revision_metadata=WorkspaceRevisionMetadata(revision=int(revision)),
    )


def with_next_revision(
    before: AutomationStudioWorkspace,
    after: AutomationStudioWorkspace,
) -> AutomationStudioWorkspace:
    candidate = _replace_revision(after, before.revision + 1)
    return require_valid_workspace(candidate)


def add_workspace_project(
    workspace: AutomationStudioWorkspace,
    project: Any,
    source_path: str | Path,
    *,
    ref_id_factory: Callable[[], str] = _new_id,
    display_alias: str = "",
) -> AutomationStudioWorkspace:
    uid = require_project_uid(project)
    if any(item.project_uid == uid for item in workspace.project_memberships):
        raise WorkspaceValidationError((f"WORKSPACE_PROJECT_ALREADY_PRESENT: {uid}",))
    membership = WorkspaceProjectMembership(
        workspace_project_ref_id=str(ref_id_factory()).strip().lower(),
        project_uid=uid,
        last_known_source_path=_normalize_path_text(source_path),
        display_alias=str(display_alias or "").strip(),
        member_state=(
            MEMBER_STATE_AVAILABLE if Path(source_path).exists() else MEMBER_STATE_MISSING
        ),
    )
    candidate = replace(
        workspace,
        project_memberships=workspace.project_memberships + (membership,),
    )
    return with_next_revision(workspace, candidate)


def remove_workspace_project(
    workspace: AutomationStudioWorkspace,
    workspace_project_ref_id: str,
) -> AutomationStudioWorkspace:
    target = str(workspace_project_ref_id or "").strip().lower()
    if target not in workspace.membership_map():
        raise KeyError(f"unknown workspace_project_ref_id: {target}")
    candidate = replace(
        workspace,
        project_memberships=tuple(
            item for item in workspace.project_memberships
            if item.workspace_project_ref_id != target
        ),
        project_cell_positions=tuple(
            item for item in workspace.project_cell_positions
            if item.workspace_project_ref_id != target
        ),
        declared_editing_relations=tuple(
            item for item in workspace.declared_editing_relations
            if item.source_workspace_project_ref_id != target
            and item.target_workspace_project_ref_id != target
        ),
    )
    return with_next_revision(workspace, candidate)


def update_workspace_project_path(
    workspace: AutomationStudioWorkspace,
    workspace_project_ref_id: str,
    new_path: str | Path,
) -> AutomationStudioWorkspace:
    target = str(workspace_project_ref_id or "").strip().lower()
    found = False
    rows: list[WorkspaceProjectMembership] = []
    for item in workspace.project_memberships:
        if item.workspace_project_ref_id == target:
            found = True
            rows.append(
                replace(
                    item,
                    last_known_source_path=_normalize_path_text(new_path),
                    member_state=(
                        MEMBER_STATE_AVAILABLE if Path(new_path).exists() else MEMBER_STATE_MISSING
                    ),
                )
            )
        else:
            rows.append(item)
    if not found:
        raise KeyError(f"unknown workspace_project_ref_id: {target}")
    return with_next_revision(workspace, replace(workspace, project_memberships=tuple(rows)))


def relink_missing_workspace_project(
    workspace: AutomationStudioWorkspace,
    workspace_project_ref_id: str,
    new_path: str | Path,
) -> AutomationStudioWorkspace:
    target = str(workspace_project_ref_id or "").strip().lower()
    membership = workspace.membership_map().get(target)
    if membership is None:
        raise KeyError(f"unknown workspace_project_ref_id: {target}")
    candidate_project = load_blueprint_v2(new_path)
    actual_uid = require_project_uid(candidate_project)
    if actual_uid != membership.project_uid:
        raise WorkspaceRelinkError(
            "WORKSPACE_RELINK_PROJECT_UID_MISMATCH: "
            f"expected={membership.project_uid} actual={actual_uid}"
        )
    return update_workspace_project_path(workspace, target, new_path)


def replace_missing_workspace_project_reference(
    workspace: AutomationStudioWorkspace,
    workspace_project_ref_id: str,
    new_path: str | Path,
) -> AutomationStudioWorkspace:
    """Explicitly replace a missing reference with a different logical project."""

    target = str(workspace_project_ref_id or "").strip().lower()
    if target not in workspace.membership_map():
        raise KeyError(f"unknown workspace_project_ref_id: {target}")
    candidate_project = load_blueprint_v2(new_path)
    replacement_uid = require_project_uid(candidate_project)
    if any(
        item.project_uid == replacement_uid
        and item.workspace_project_ref_id != target
        for item in workspace.project_memberships
    ):
        raise WorkspaceValidationError(
            (f"WORKSPACE_PROJECT_ALREADY_PRESENT: {replacement_uid}",)
        )
    rows = tuple(
        replace(
            item,
            project_uid=replacement_uid,
            last_known_source_path=_normalize_path_text(new_path),
            member_state=MEMBER_STATE_AVAILABLE,
        )
        if item.workspace_project_ref_id == target
        else item
        for item in workspace.project_memberships
    )
    return with_next_revision(workspace, replace(workspace, project_memberships=rows))


WORKSPACE_PROJECT_GRID_COLUMNS = 4
WORKSPACE_PROJECT_GRID_X_STEP = 430.0
WORKSPACE_PROJECT_GRID_Y_STEP = 310.0


def _default_workspace_project_position(
    workspace: AutomationStudioWorkspace,
) -> tuple[float, float]:
    occupied = {
        (float(item.x), float(item.y))
        for item in workspace.project_cell_positions
    }
    slot = 0
    while True:
        row, column = divmod(slot, WORKSPACE_PROJECT_GRID_COLUMNS)
        candidate = (
            float(column) * WORKSPACE_PROJECT_GRID_X_STEP,
            float(row) * WORKSPACE_PROJECT_GRID_Y_STEP,
        )
        if candidate not in occupied:
            return candidate
        slot += 1


def add_workspace_project_with_position(
    workspace: AutomationStudioWorkspace,
    project: Any,
    source_path: str | Path,
    *,
    ref_id_factory: Callable[[], str] = _new_id,
    display_alias: str = "",
    x: float | None = None,
    y: float | None = None,
) -> AutomationStudioWorkspace:
    """Atomically add membership and its world-space editing position."""

    uid = require_project_uid(project)
    if any(item.project_uid == uid for item in workspace.project_memberships):
        raise WorkspaceValidationError((f"WORKSPACE_PROJECT_ALREADY_PRESENT: {uid}",))
    ref_id = str(ref_id_factory()).strip().lower()
    membership = WorkspaceProjectMembership(
        workspace_project_ref_id=ref_id,
        project_uid=uid,
        last_known_source_path=_normalize_path_text(source_path),
        display_alias=str(display_alias or "").strip(),
        member_state=(
            MEMBER_STATE_AVAILABLE if Path(source_path).exists() else MEMBER_STATE_MISSING
        ),
    )
    default_x, default_y = _default_workspace_project_position(workspace)
    position = WorkspaceProjectCellPosition(
        workspace_project_ref_id=ref_id,
        x=default_x if x is None else float(x),
        y=default_y if y is None else float(y),
    )
    candidate = replace(
        workspace,
        project_memberships=workspace.project_memberships + (membership,),
        project_cell_positions=workspace.project_cell_positions + (position,),
    )
    return with_next_revision(workspace, candidate)


def set_workspace_project_position(
    workspace: AutomationStudioWorkspace,
    workspace_project_ref_id: str,
    *,
    x: float,
    y: float,
) -> AutomationStudioWorkspace:
    target = str(workspace_project_ref_id or "").strip().lower()
    if target not in workspace.membership_map():
        raise KeyError(f"unknown workspace_project_ref_id: {target}")
    next_position = WorkspaceProjectCellPosition(target, float(x), float(y))
    current = workspace.position_map().get(target)
    if current == next_position:
        return workspace
    positions = tuple(
        next_position if item.workspace_project_ref_id == target else item
        for item in workspace.project_cell_positions
    )
    if current is None:
        positions = positions + (next_position,)
    return with_next_revision(
        workspace,
        replace(workspace, project_cell_positions=positions),
    )


def add_workspace_editing_relation(
    workspace: AutomationStudioWorkspace,
    *,
    relation_kind: str,
    source_workspace_project_ref_id: str,
    target_workspace_project_ref_id: str = "",
    resource_ref: str = "",
    relation_id_factory: Callable[[], str] = _new_id,
) -> AutomationStudioWorkspace:
    relation = WorkspaceDeclaredEditingRelation(
        relation_id=str(relation_id_factory()).strip().lower(),
        relation_kind=str(relation_kind or "").strip(),
        source_workspace_project_ref_id=str(
            source_workspace_project_ref_id or ""
        ).strip().lower(),
        target_workspace_project_ref_id=str(
            target_workspace_project_ref_id or ""
        ).strip().lower(),
        resource_ref=str(resource_ref or "").strip(),
    )
    candidate = replace(
        workspace,
        declared_editing_relations=workspace.declared_editing_relations + (relation,),
    )
    return with_next_revision(workspace, candidate)


def remove_workspace_editing_relation(
    workspace: AutomationStudioWorkspace,
    relation_id: str,
) -> AutomationStudioWorkspace:
    target = str(relation_id or "").strip().lower()
    if not any(item.relation_id == target for item in workspace.declared_editing_relations):
        raise KeyError(f"unknown workspace relation_id: {target}")
    return with_next_revision(
        workspace,
        replace(
            workspace,
            declared_editing_relations=tuple(
                item for item in workspace.declared_editing_relations
                if item.relation_id != target
            ),
        ),
    )


def update_workspace_project_alias(
    workspace: AutomationStudioWorkspace,
    workspace_project_ref_id: str,
    display_alias: str,
) -> AutomationStudioWorkspace:
    target = str(workspace_project_ref_id or "").strip().lower()
    if target not in workspace.membership_map():
        raise KeyError(f"unknown workspace_project_ref_id: {target}")
    alias = str(display_alias or "").strip()
    rows = tuple(
        replace(item, display_alias=alias)
        if item.workspace_project_ref_id == target
        else item
        for item in workspace.project_memberships
    )
    if rows == workspace.project_memberships:
        return workspace
    return with_next_revision(workspace, replace(workspace, project_memberships=rows))


def deterministic_ephemeral_workspace(
    project_documents: Iterable[Any],
    *,
    display_name: str = "当前项目空间",
) -> AutomationStudioWorkspace:
    """Build one session-stable legacy workspace without writing to disk.

    Legacy projects receive an in-memory random project_uid exactly once.  The
    generated workspace/ref ids then derive only from those stable logical ids,
    never from path, file name, display name, enumeration index or Python hash.
    """

    entries: list[tuple[str, Any]] = []
    for document in project_documents:
        project = getattr(document, "project", document)
        identity_was_missing = not has_explicit_project_editing_identity(project)
        uid = materialize_project_editing_identity(project).project_uid
        if identity_was_missing and hasattr(document, "dirty"):
            document.dirty = True
        entries.append((uid, document))
    entries.sort(key=lambda item: item[0])
    seed = "|".join(uid for uid, _document in entries) or "empty"
    workspace_id = uuid5(NAMESPACE_URL, f"automation-studio-ephemeral:{seed}").hex
    memberships: list[WorkspaceProjectMembership] = []
    for uid, document in entries:
        ref_id = uuid5(NAMESPACE_URL, f"{workspace_id}:{uid}").hex
        path = getattr(document, "project_path", None)
        memberships.append(
            WorkspaceProjectMembership(
                workspace_project_ref_id=ref_id,
                project_uid=uid,
                last_known_source_path=(
                    _normalize_path_text(path) if path is not None else f"memory://{uid}"
                ),
                display_alias=str(getattr(document, "display_name", "") or ""),
                member_state=(
                    MEMBER_STATE_AVAILABLE
                    if path is None or Path(path).exists()
                    else MEMBER_STATE_MISSING
                ),
            )
        )
    return require_valid_workspace(
        AutomationStudioWorkspace(
            workspace_id=workspace_id,
            display_name=display_name,
            project_memberships=tuple(memberships),
        )
    )


def reconcile_ephemeral_workspace(
    workspace: AutomationStudioWorkspace,
    project_documents: Iterable[Any],
) -> AutomationStudioWorkspace:
    """Reconcile the unsaved legacy projection without replacing stable members.

    A session may open or close Blueprint documents after the initial ephemeral
    Workspace has been created.  Existing ``workspace_project_ref_id`` values
    and positions must survive that change; only genuinely new projects receive
    a new deterministic membership and the next free position.  This is a
    projection update, not a user-authored history command.
    """

    current_by_uid = {
        item.project_uid: item for item in workspace.project_memberships
    }
    current_positions = workspace.position_map()
    entries: list[tuple[str, Any]] = []
    for document in project_documents:
        project = getattr(document, "project", document)
        identity_was_missing = not has_explicit_project_editing_identity(project)
        uid = materialize_project_editing_identity(project).project_uid
        if identity_was_missing and hasattr(document, "dirty"):
            document.dirty = True
        entries.append((uid, document))
    entries.sort(key=lambda item: item[0])

    memberships: list[WorkspaceProjectMembership] = []
    positions: list[WorkspaceProjectCellPosition] = []
    occupied = {
        (float(item.x), float(item.y)) for item in workspace.project_cell_positions
    }

    def next_position() -> tuple[float, float]:
        slot = 0
        while True:
            row, column = divmod(slot, WORKSPACE_PROJECT_GRID_COLUMNS)
            candidate = (
                float(column) * WORKSPACE_PROJECT_GRID_X_STEP,
                float(row) * WORKSPACE_PROJECT_GRID_Y_STEP,
            )
            if candidate not in occupied:
                occupied.add(candidate)
                return candidate
            slot += 1

    for uid, document in entries:
        path = getattr(document, "project_path", None)
        previous = current_by_uid.get(uid)
        ref_id = (
            previous.workspace_project_ref_id
            if previous is not None
            else uuid5(NAMESPACE_URL, f"{workspace.workspace_id}:{uid}").hex
        )
        memberships.append(
            WorkspaceProjectMembership(
                workspace_project_ref_id=ref_id,
                project_uid=uid,
                last_known_source_path=(
                    _normalize_path_text(path) if path is not None else f"memory://{uid}"
                ),
                display_alias=str(getattr(document, "display_name", "") or ""),
                member_state=(
                    MEMBER_STATE_AVAILABLE
                    if path is None or Path(path).exists()
                    else MEMBER_STATE_MISSING
                ),
                visibility=(
                    previous.visibility if previous is not None else VISIBILITY_VISIBLE
                ),
            )
        )
        previous_position = current_positions.get(ref_id)
        if previous_position is not None:
            positions.append(previous_position)
        else:
            x, y = next_position()
            positions.append(WorkspaceProjectCellPosition(ref_id, x, y))

    candidate = replace(
        workspace,
        project_memberships=tuple(memberships),
        project_cell_positions=tuple(positions),
        declared_editing_relations=(),
    )
    if candidate.to_dict() == workspace.to_dict():
        return workspace
    return with_next_revision(workspace, candidate)


def load_workspace(path: str | Path) -> AutomationStudioWorkspace:
    source = Path(path)
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise WorkspaceValidationError(("WORKSPACE_ROOT_INVALID: expected object",))
    return AutomationStudioWorkspace.from_dict(payload)


def save_workspace_atomic(
    workspace: AutomationStudioWorkspace,
    path: str | Path,
) -> None:
    """Validate and atomically replace one workspace file.

    The temporary file lives beside the target so os.replace remains atomic on
    the same filesystem.  A failed write leaves the previous file untouched.
    """

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        require_valid_workspace(workspace).to_dict(),
        ensure_ascii=False,
        indent=2,
        sort_keys=False,
        allow_nan=False,
    ) + "\n"
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
        temp_path = None
        try:
            directory_fd = os.open(target.parent, os.O_RDONLY)
        except (AttributeError, OSError):
            directory_fd = None
        if directory_fd is not None:
            try:
                os.fsync(directory_fd)
            except OSError:
                pass
            finally:
                os.close(directory_fd)
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
