from __future__ import annotations

"""PJF6 read-only Project Context projection for product Workbenches.

This module converts the durable PJF5 role selections into a bounded, read-only
snapshot that UI/product surfaces can consume without duplicating Project
identity, Asset Index, resolution, or domain authority.

Configured selections are always resolved through the sealed PJF3 resolver.
An unset role is represented explicitly as UNSET. A configured but
MISSING/DRIFTED/AMBIGUOUS role is never replaced by a legacy path.
"""

from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from automation_studio.koyori_project_context import (
    KoyoriProjectContextError,
    KoyoriProjectContextStore,
    ROLE_WINDOW_TARGET,
    SUPPORTED_CONTEXT_ROLES,
    load_project_context_store,
)
from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver
from automation_studio.koyori_project_recovery import verify_project_window_target_resolution


WORKBENCH_CONTEXT_UNSET = "UNSET"


@dataclass(frozen=True, slots=True)
class KoyoriProjectWorkbenchRole:
    role: str
    configured: bool
    asset_id: str = ""
    asset_kind: str = ""
    status: str = WORKBENCH_CONTEXT_UNSET
    resolved_path: str = ""
    authority: str = ""
    exact_identity_verified: bool = False
    stable_identity_type: str = ""
    stable_identity: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "stable_identity",
            MappingProxyType(dict(self.stable_identity or {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "configured": bool(self.configured),
            "asset_id": self.asset_id,
            "asset_kind": self.asset_kind,
            "status": self.status,
            "resolved_path": self.resolved_path,
            "authority": self.authority,
            "exact_identity_verified": bool(self.exact_identity_verified),
            "stable_identity_type": self.stable_identity_type,
            "stable_identity": dict(self.stable_identity),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectWorkbenchContext:
    project_id: str
    project_root: str
    manifest_path: str
    context_revision: int
    roles: Mapping[str, KoyoriProjectWorkbenchRole]

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", MappingProxyType(dict(self.roles)))

    def role(self, role: str) -> KoyoriProjectWorkbenchRole:
        item = self.roles.get(role)
        if item is None:
            raise KoyoriProjectContextError(
                f"KOYORI_PROJECT_WORKBENCH_CONTEXT_ROLE_NOT_PROJECTED:{role}"
            )
        return item

    def optional_resolved_path(self, role: str) -> Path | None:
        item = self.role(role)
        if not item.configured:
            return None
        if item.status != "RESOLVED" or not item.resolved_path:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_WORKBENCH_CONTEXT_SELECTION_UNRESOLVED:"
                f"role={role}:asset_id={item.asset_id}:status={item.status}"
            )
        return Path(item.resolved_path).resolve(strict=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "project_root": self.project_root,
            "manifest_path": self.manifest_path,
            "context_revision": int(self.context_revision),
            "roles": {
                role: item.to_dict()
                for role, item in sorted(self.roles.items())
            },
        }


def load_koyori_project_workbench_context(
    project_manifest_path: str | Path,
    *,
    roles: Iterable[str] | None = None,
) -> KoyoriProjectWorkbenchContext:
    store: KoyoriProjectContextStore = load_project_context_store(
        project_manifest_path
    )
    context = store.load()
    wanted = tuple(roles if roles is not None else sorted(SUPPORTED_CONTEXT_ROLES))
    if len(wanted) != len(set(wanted)):
        raise KoyoriProjectContextError(
            "KOYORI_PROJECT_WORKBENCH_CONTEXT_ROLE_DUPLICATE"
        )
    unknown = [role for role in wanted if role not in SUPPORTED_CONTEXT_ROLES]
    if unknown:
        raise KoyoriProjectContextError(
            "KOYORI_PROJECT_WORKBENCH_CONTEXT_ROLE_UNSUPPORTED:"
            + ",".join(sorted(set(unknown)))
        )

    index = store.asset_index_store.load().index
    by_id = {asset.asset_id: asset for asset in index.assets}
    projected: dict[str, KoyoriProjectWorkbenchRole] = {}
    for role in wanted:
        asset_id = str(context.selections.get(role, "") or "").strip()
        if not asset_id:
            projected[role] = KoyoriProjectWorkbenchRole(
                role=role,
                configured=False,
            )
            continue

        selection = store.resolve_selection(role)
        if selection.asset_id != asset_id:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_WORKBENCH_CONTEXT_CHANGED:selection"
            )
        asset = by_id.get(asset_id)
        if asset is None:
            raise KoyoriProjectContextError(
                f"KOYORI_PROJECT_CONTEXT_SELECTED_ASSET_NOT_INDEXED:{asset_id}"
            )
        status = selection.status
        resolved_path = selection.resolved_path
        exact_identity_verified = selection.exact_identity_verified
        if role == ROLE_WINDOW_TARGET:
            resolution = verify_project_window_target_resolution(
                asset, KoyoriProjectAssetResolver(store.asset_index_store).resolve_asset(asset_id)
            )
            status = resolution.status
            resolved_path = resolution.resolved_path
            exact_identity_verified = resolution.exact_identity_verified
        projected[role] = KoyoriProjectWorkbenchRole(
            role=role,
            configured=True,
            asset_id=asset_id,
            asset_kind=selection.asset_kind,
            status=status,
            resolved_path=resolved_path,
            authority=selection.authority,
            exact_identity_verified=exact_identity_verified,
            stable_identity_type=asset.stable_identity.identity_type,
            stable_identity=dict(asset.stable_identity.identity),
        )

    # Resolver reads must belong to the same persisted context/index revision.
    if (
        store.load().context_revision != context.context_revision
        or store.asset_index_store.load().index.index_revision != index.index_revision
    ):
        raise KoyoriProjectContextError(
            "KOYORI_PROJECT_WORKBENCH_CONTEXT_CHANGED:revision"
        )
    return KoyoriProjectWorkbenchContext(
        project_id=context.project_id,
        project_root=store.project_root.as_posix(),
        manifest_path=store.manifest_document.manifest_path.as_posix(),
        context_revision=context.context_revision,
        roles=projected,
    )


def project_workbench_context_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "read_only_project_context_projection": True,
        "project_selection_mutation_authority": False,
        "asset_identity_authority": False,
        "asset_relationship_authority": False,
        "asset_resolution_implementation_authority": False,
        "asset_payload_mutation_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }


__all__ = [
    "KoyoriProjectWorkbenchContext",
    "KoyoriProjectWorkbenchRole",
    "WORKBENCH_CONTEXT_UNSET",
    "load_koyori_project_workbench_context",
    "project_workbench_context_authority_facts",
]
