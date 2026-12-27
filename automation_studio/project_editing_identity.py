from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any, Callable, Mapping, TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project

PROJECT_EDITING_IDENTITY_SCHEMA = "automation_studio_project_editing_identity_v1"
PROJECT_EDITING_IDENTITY_SCHEMA_VERSION = 1
PROJECT_EDITING_IDENTITY_CONTRACT = (
    "saved_project_owned_stable_project_uid_and_explicit_file_operation_semantics_v0_1"
)
PROJECT_EDITING_IDENTITY_TOP_LEVEL_KEYS: tuple[str, ...] = (
    "project_editing_identity_schema",
    "project_editing_identity_schema_version",
    "project_editing_identity",
)

_PROJECT_UID_RE = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True, slots=True)
class ProjectEditingIdentity:
    """Editing-only permanent identity owned by one logical project.

    The identity deliberately contains no path, file name, display name,
    document/tab index, runtime plan identity or Python hash.  Moving or
    renaming the project file therefore cannot change the logical project.
    """

    project_uid: str
    project_schema_version: int = PROJECT_EDITING_IDENTITY_SCHEMA_VERSION

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProjectEditingIdentity":
        data = dict(payload or {})
        identity = cls(
            project_uid=str(data.get("project_uid", "") or "").strip().lower(),
            project_schema_version=int(
                data.get(
                    "project_schema_version",
                    PROJECT_EDITING_IDENTITY_SCHEMA_VERSION,
                )
                or PROJECT_EDITING_IDENTITY_SCHEMA_VERSION
            ),
        )
        require_valid_project_editing_identity(identity)
        return identity

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_uid": self.project_uid,
            "project_schema_version": int(self.project_schema_version),
        }


class ProjectEditingIdentityError(ValueError):
    pass


def new_project_uid() -> str:
    return uuid4().hex


def require_valid_project_editing_identity(
    identity: ProjectEditingIdentity,
) -> ProjectEditingIdentity:
    uid = str(identity.project_uid or "").strip().lower()
    if not _PROJECT_UID_RE.fullmatch(uid):
        raise ProjectEditingIdentityError(
            "PROJECT_UID_INVALID: project_uid must be 32 lowercase hexadecimal characters"
        )
    if int(identity.project_schema_version) != PROJECT_EDITING_IDENTITY_SCHEMA_VERSION:
        raise ProjectEditingIdentityError(
            "PROJECT_EDITING_IDENTITY_VERSION_UNSUPPORTED: "
            f"{identity.project_schema_version!r}"
        )
    return identity


def has_explicit_project_editing_identity(project: Any) -> bool:
    identity = getattr(project, "project_editing_identity", None)
    return (
        isinstance(identity, ProjectEditingIdentity)
        and str(getattr(project, "project_editing_identity_schema", "") or "")
        == PROJECT_EDITING_IDENTITY_SCHEMA
        and int(
            getattr(project, "project_editing_identity_schema_version", 0) or 0
        )
        == PROJECT_EDITING_IDENTITY_SCHEMA_VERSION
    )


def project_uid(project: Any) -> str:
    if not has_explicit_project_editing_identity(project):
        return ""
    identity = require_valid_project_editing_identity(project.project_editing_identity)
    return identity.project_uid


def require_project_uid(project: Any) -> str:
    uid = project_uid(project)
    if not uid:
        raise ProjectEditingIdentityError(
            "PROJECT_UID_MISSING: materialize and save project editing identity first"
        )
    return uid


def materialize_project_editing_identity(
    project: Any,
    *,
    uid_factory: Callable[[], str] = new_project_uid,
) -> ProjectEditingIdentity:
    """Materialize one explicit permanent project identity in memory.

    Legacy projects remain byte-shape compatible until this explicit editing
    operation occurs.  The caller is responsible for marking its document dirty
    and saving the project through the normal document lifecycle.
    """

    if has_explicit_project_editing_identity(project):
        return require_valid_project_editing_identity(project.project_editing_identity)
    candidate = ProjectEditingIdentity(project_uid=str(uid_factory()).strip().lower())
    require_valid_project_editing_identity(candidate)
    project.project_editing_identity_schema = PROJECT_EDITING_IDENTITY_SCHEMA
    project.project_editing_identity_schema_version = (
        PROJECT_EDITING_IDENTITY_SCHEMA_VERSION
    )
    project.project_editing_identity = candidate
    return candidate


def assign_new_project_editing_identity(
    project: Any,
    *,
    uid_factory: Callable[[], str] = new_project_uid,
) -> ProjectEditingIdentity:
    """Assign a fresh logical identity for an explicit Duplicate/Save Copy As."""

    candidate = ProjectEditingIdentity(project_uid=str(uid_factory()).strip().lower())
    require_valid_project_editing_identity(candidate)
    project.project_editing_identity_schema = PROJECT_EDITING_IDENTITY_SCHEMA
    project.project_editing_identity_schema_version = (
        PROJECT_EDITING_IDENTITY_SCHEMA_VERSION
    )
    project.project_editing_identity = candidate
    return candidate


def duplicate_project_with_new_identity(
    project: "BlueprintV2Project",
    *,
    uid_factory: Callable[[], str] = new_project_uid,
) -> "BlueprintV2Project":
    """Clone project content while creating an independent logical project."""

    from automation_studio.blueprint_v2.models import BlueprintV2Project

    clone = BlueprintV2Project.from_dict(deepcopy(project.to_dict()))
    assign_new_project_editing_identity(clone, uid_factory=uid_factory)
    return clone


def validate_project_editing_identity_bindings(project: Any) -> tuple[str, ...]:
    fields_present = any(
        bool(getattr(project, key, None))
        for key in (
            "project_editing_identity_schema",
            "project_editing_identity_schema_version",
            "project_editing_identity",
        )
    )
    if not fields_present:
        return ()
    errors: list[str] = []
    if (
        str(getattr(project, "project_editing_identity_schema", "") or "")
        != PROJECT_EDITING_IDENTITY_SCHEMA
    ):
        errors.append("PROJECT_EDITING_IDENTITY_SCHEMA_INVALID")
    if (
        int(getattr(project, "project_editing_identity_schema_version", 0) or 0)
        != PROJECT_EDITING_IDENTITY_SCHEMA_VERSION
    ):
        errors.append("PROJECT_EDITING_IDENTITY_SCHEMA_VERSION_INVALID")
    identity = getattr(project, "project_editing_identity", None)
    if not isinstance(identity, ProjectEditingIdentity):
        errors.append("PROJECT_EDITING_IDENTITY_PAYLOAD_MISSING")
    else:
        try:
            require_valid_project_editing_identity(identity)
        except ProjectEditingIdentityError as exc:
            errors.append(str(exc))
    return tuple(errors)


def strip_project_editing_identity_metadata(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Remove editing-only project identity from product protocol identity."""

    normalized = dict(payload)
    for key in PROJECT_EDITING_IDENTITY_TOP_LEVEL_KEYS:
        normalized.pop(key, None)
    return normalized
