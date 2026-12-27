from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Iterable, Mapping, Sequence

from automation_studio.product_run_viewmodel import ProductRunViewModel

from .documents.models import BlueprintDocument
from .failure_evidence_drilldown import FailureEvidenceDrilldownSnapshot
from .project_navigation import ProjectSpaceViewModel

PROJECT_QUICK_SWITCHER_SCHEMA = "project_quick_switcher_v0_1"
PROJECT_QUICK_SWITCHER_CONTRACT = (
    "single_navigation_store_identity_pinned_search_and_favorites_v0_1"
)


class QuickSwitchKind(str, Enum):
    PROJECT = "project"
    MODULE = "module"
    DOCUMENT = "document"
    INSTANCE = "instance"
    PANEL = "panel"
    NODE = "node"
    RESOURCE = "resource"
    FAILURE = "failure"
    RUN_STATUS = "run_status"


class QuickSwitchRoute(str, Enum):
    DOCUMENT_EDITOR = "document_editor"
    INSTANCE_EDITOR = "instance_editor"
    PANEL = "panel"
    PROJECT_MODULE_SPACE = "project_module_space"
    MODULE_DETAIL = "module_detail"
    MODULE_EDITOR_PORTAL = "module_editor_portal"
    NODE_EDITOR = "node_editor"
    RESOURCE_PANEL = "resource_panel"
    FAILURE_DETAIL = "failure_detail"
    RUNTIME_DEBUG = "runtime_debug"


@dataclass(frozen=True, slots=True)
class QuickSwitchTarget:
    schema: str
    contract: str
    target_id: str
    kind: QuickSwitchKind
    route: QuickSwitchRoute
    project_id: str
    document_id: str
    label: str
    subtitle: str
    search_text: str
    module_id: str = ""
    node_id: str = ""
    resource_id: str = ""
    panel_key: str = ""
    run_id: str = ""
    source_identity: str = ""
    status: str = ""
    favorite_eligible: bool = True
    favorite: bool = False


@dataclass(frozen=True, slots=True)
class QuickSwitchCatalog:
    schema: str
    contract: str
    revision: int
    targets: tuple[QuickSwitchTarget, ...]


@dataclass(frozen=True, slots=True)
class QuickSwitchSearchResult:
    query: str
    catalog_revision: int
    matches: tuple[QuickSwitchTarget, ...]


@dataclass(frozen=True, slots=True)
class FavoriteIdentitySnapshot:
    schema: str
    revision: int
    target_ids: tuple[str, ...]


class FavoriteIdentityStore:
    """Stores stable editing target identities only; it owns no route or selection."""

    def __init__(self, target_ids: Iterable[str] = ()) -> None:
        normalized = tuple(sorted({str(item) for item in target_ids if str(item)}))
        self._snapshot = FavoriteIdentitySnapshot(
            schema="project_quick_switcher_favorites_v0_1",
            revision=0,
            target_ids=normalized,
        )

    def snapshot(self) -> FavoriteIdentitySnapshot:
        return self._snapshot

    def contains(self, target_id: str) -> bool:
        return str(target_id or "") in self._snapshot.target_ids

    def set_favorite(self, target_id: str, enabled: bool) -> FavoriteIdentitySnapshot:
        identity = str(target_id or "")
        if not identity:
            raise ValueError("target_id is required")
        values = set(self._snapshot.target_ids)
        if enabled:
            values.add(identity)
        else:
            values.discard(identity)
        normalized = tuple(sorted(values))
        if normalized == self._snapshot.target_ids:
            return self._snapshot
        self._snapshot = FavoriteIdentitySnapshot(
            schema=self._snapshot.schema,
            revision=self._snapshot.revision + 1,
            target_ids=normalized,
        )
        return self._snapshot

    def toggle(self, target_id: str) -> FavoriteIdentitySnapshot:
        return self.set_favorite(target_id, not self.contains(target_id))

    def retain_known(self, target_ids: Iterable[str]) -> FavoriteIdentitySnapshot:
        """Drop stale favorites without retargeting surviving stable identities."""

        known = {str(item) for item in target_ids if str(item)}
        retained = tuple(item for item in self._snapshot.target_ids if item in known)
        if retained == self._snapshot.target_ids:
            return self._snapshot
        self._snapshot = FavoriteIdentitySnapshot(
            schema=self._snapshot.schema,
            revision=self._snapshot.revision + 1,
            target_ids=retained,
        )
        return self._snapshot


def _normalized_text(*values: object) -> str:
    return " ".join(str(value or "").strip() for value in values if str(value or "").strip()).casefold()


def _target(
    *,
    target_id: str,
    kind: QuickSwitchKind,
    route: QuickSwitchRoute,
    project_id: str,
    document_id: str,
    label: str,
    subtitle: str,
    keywords: Sequence[object] = (),
    module_id: str = "",
    node_id: str = "",
    resource_id: str = "",
    panel_key: str = "",
    run_id: str = "",
    source_identity: str = "",
    status: str = "",
    favorite_eligible: bool = True,
) -> QuickSwitchTarget:
    return QuickSwitchTarget(
        schema=PROJECT_QUICK_SWITCHER_SCHEMA,
        contract=PROJECT_QUICK_SWITCHER_CONTRACT,
        target_id=str(target_id),
        kind=kind,
        route=route,
        project_id=str(project_id),
        document_id=str(document_id),
        label=str(label),
        subtitle=str(subtitle),
        search_text=_normalized_text(
            label,
            subtitle,
            kind.value,
            route.value,
            project_id,
            document_id,
            module_id,
            node_id,
            resource_id,
            panel_key,
            run_id,
            source_identity,
            status,
            *keywords,
        ),
        module_id=str(module_id),
        node_id=str(node_id),
        resource_id=str(resource_id),
        panel_key=str(panel_key),
        run_id=str(run_id),
        source_identity=str(source_identity),
        status=str(status),
        favorite_eligible=bool(favorite_eligible),
    )


def build_quick_switch_catalog(
    projects: Iterable[ProjectSpaceViewModel],
    documents: Iterable[BlueprintDocument],
    *,
    failure_drilldowns: Mapping[str, FailureEvidenceDrilldownSnapshot] | None = None,
    runtime_views: Mapping[str, ProductRunViewModel] | None = None,
    revision: int = 0,
) -> QuickSwitchCatalog:
    """Build a deterministic read-only search projection from existing editing/runtime facts."""

    project_rows = tuple(projects)
    document_by_id = {item.document_id: item for item in documents}
    failures = dict(failure_drilldowns or {})
    views = dict(runtime_views or {})
    targets: list[QuickSwitchTarget] = []

    for project in sorted(project_rows, key=lambda item: item.identity.project_id):
        identity = project.identity
        document = document_by_id.get(identity.document_id)
        targets.append(
            _target(
                target_id=f"quick:project:{identity.project_id}",
                kind=QuickSwitchKind.PROJECT,
                route=QuickSwitchRoute.PROJECT_MODULE_SPACE,
                project_id=identity.project_id,
                document_id=identity.document_id,
                label=identity.display_name,
                subtitle=identity.project_path or "<内存项目>",
                source_identity=identity.source_identity,
                status=project.status_badge.label or project.status_badge.status,
                keywords=("项目", "project", "模块地图", project.warning_count, project.error_count),
            )
        )
        for module in sorted(project.modules, key=lambda item: item.identity.module_id):
            targets.append(
                _target(
                    target_id=f"quick:module:{module.identity.module_id}",
                    kind=QuickSwitchKind.MODULE,
                    route=QuickSwitchRoute.MODULE_EDITOR_PORTAL,
                    project_id=identity.project_id,
                    document_id=identity.document_id,
                    module_id=module.identity.module_id,
                    label=module.label,
                    subtitle=f"{identity.display_name} · {module.editor_label}",
                    status=module.status_badge.label or module.status_badge.status,
                    keywords=(module.identity.module_kind, module.description, "模块", "module"),
                )
            )

        if document is not None:
            for node in sorted(document.project.nodes, key=lambda item: str(item.id)):
                label = str(node.title or node.id)
                targets.append(
                    _target(
                        target_id=f"quick:node:{identity.project_id}:{node.id}",
                        kind=QuickSwitchKind.NODE,
                        route=QuickSwitchRoute.NODE_EDITOR,
                        project_id=identity.project_id,
                        document_id=identity.document_id,
                        node_id=str(node.id),
                        label=label,
                        subtitle=f"{identity.display_name} · {node.spec}",
                        keywords=(node.id, node.spec, node.note, "节点", "node"),
                    )
                )
            for resource in sorted(document.project.resources, key=lambda item: str(item.id)):
                label = str(resource.name or resource.id)
                targets.append(
                    _target(
                        target_id=f"quick:resource:{identity.project_id}:{resource.id}",
                        kind=QuickSwitchKind.RESOURCE,
                        route=QuickSwitchRoute.RESOURCE_PANEL,
                        project_id=identity.project_id,
                        document_id=identity.document_id,
                        resource_id=str(resource.id),
                        label=label,
                        subtitle=f"{identity.display_name} · {resource.resource_type}",
                        keywords=(resource.id, resource.resource_type, resource.note, "资源", "模板", "resource", "template"),
                    )
                )

        view = views.get(identity.project_id)
        if view is not None and str(getattr(view, "run_id", "") or ""):
            lifecycle = str(getattr(view, "lifecycle_state", "") or "UNKNOWN")
            run_id = str(getattr(view, "run_id", "") or "")
            targets.append(
                _target(
                    target_id=f"quick:run:{identity.project_id}:{run_id}",
                    kind=QuickSwitchKind.RUN_STATUS,
                    route=QuickSwitchRoute.RUNTIME_DEBUG,
                    project_id=identity.project_id,
                    document_id=identity.document_id,
                    run_id=run_id,
                    label=f"运行：{lifecycle}",
                    subtitle=f"{identity.display_name} · {run_id}",
                    status=lifecycle,
                    keywords=("运行", "状态", "run", "runtime", getattr(view, "terminal_reason", "")),
                    favorite_eligible=False,
                )
            )

        failure = failures.get(identity.project_id)
        if failure is not None and bool(getattr(failure, "accepted", False)):
            failure_run_id = str(getattr(failure, "run_id", "") or "")
            source_identity = str(getattr(failure, "source_identity", "") or "")
            raw_status = getattr(failure, "status", "") or "FAILED"
            status = str(getattr(raw_status, "value", raw_status))
            targets.append(
                _target(
                    target_id=(
                        f"quick:failure:{identity.project_id}:{failure_run_id}:"
                        f"{source_identity or getattr(failure, 'source_id', '')}"
                    ),
                    kind=QuickSwitchKind.FAILURE,
                    route=QuickSwitchRoute.FAILURE_DETAIL,
                    project_id=identity.project_id,
                    document_id=identity.document_id,
                    module_id=str(getattr(failure, "source_module_id", "") or ""),
                    run_id=failure_run_id,
                    source_identity=source_identity,
                    label=str(getattr(failure, "title", "") or "运行故障"),
                    subtitle=f"{identity.display_name} · {status}",
                    status=status,
                    keywords=(
                        "错误",
                        "故障",
                        "失败",
                        "blocked",
                        "failure",
                        getattr(failure, "terminal_reason", ""),
                        getattr(failure, "rejection_reason", ""),
                    ),
                    favorite_eligible=False,
                )
            )

    unique: dict[str, QuickSwitchTarget] = {}
    for item in targets:
        unique.setdefault(item.target_id, item)
    ordered = tuple(
        unique[key]
        for key in sorted(
            unique,
            key=lambda target_id: (
                unique[target_id].kind.value,
                unique[target_id].project_id,
                unique[target_id].label.casefold(),
                target_id,
            ),
        )
    )
    return QuickSwitchCatalog(
        schema=PROJECT_QUICK_SWITCHER_SCHEMA,
        contract=PROJECT_QUICK_SWITCHER_CONTRACT,
        revision=max(0, int(revision)),
        targets=ordered,
    )


def apply_favorites(
    catalog: QuickSwitchCatalog,
    favorites: FavoriteIdentitySnapshot | FavoriteIdentityStore,
) -> QuickSwitchCatalog:
    snapshot = favorites.snapshot() if isinstance(favorites, FavoriteIdentityStore) else favorites
    favorite_ids = set(snapshot.target_ids)
    return replace(
        catalog,
        targets=tuple(
            replace(item, favorite=item.favorite_eligible and item.target_id in favorite_ids)
            for item in catalog.targets
        ),
    )


def search_quick_switch_catalog(
    catalog: QuickSwitchCatalog,
    query: str,
    *,
    limit: int = 100,
) -> QuickSwitchSearchResult:
    normalized_query = str(query or "").strip().casefold()
    tokens = tuple(token for token in normalized_query.split() if token)

    def score(item: QuickSwitchTarget) -> tuple[int, int, str, str]:
        exact = int(bool(normalized_query) and item.label.casefold() == normalized_query)
        prefix = int(bool(normalized_query) and item.label.casefold().startswith(normalized_query))
        return (-int(item.favorite), -exact * 4 - prefix * 2, item.kind.value, item.label.casefold())

    matches = [
        item
        for item in catalog.targets
        if not tokens or all(token in item.search_text for token in tokens)
    ]
    matches.sort(key=score)
    bounded = tuple(matches[: max(1, int(limit))])
    return QuickSwitchSearchResult(
        query=str(query or ""),
        catalog_revision=catalog.revision,
        matches=bounded,
    )


def target_by_id(catalog: QuickSwitchCatalog, target_id: str) -> QuickSwitchTarget | None:
    identity = str(target_id or "")
    return next((item for item in catalog.targets if item.target_id == identity), None)




def build_canvas_global_search_catalog(
    documents: Iterable[BlueprintDocument],
    *,
    panel_labels: Mapping[str, str] | None = None,
    runtime_views: Mapping[str, ProductRunViewModel] | None = None,
    revision: int = 0,
) -> QuickSwitchCatalog:
    """Build the GraphCanvas-era global search projection.

    This catalog intentionally excludes retired ProjectSpace/ModuleSpace/Portal
    routes.  Every target resolves to an open BlueprintDocument, a canonical
    SubBlueprintInstance, a normal node/resource, a current run/failure fact, or
    an existing workbench panel.
    """

    views = dict(runtime_views or {})
    targets: list[QuickSwitchTarget] = []
    rows = tuple(documents)
    for document in rows:
        project = document.project
        document_id = str(document.document_id)
        project_id = document_id
        path_text = str(document.project_path) if document.project_path else "<内存蓝图>"
        targets.append(
            _target(
                target_id=f"global:document:{document_id}",
                kind=QuickSwitchKind.DOCUMENT,
                route=QuickSwitchRoute.DOCUMENT_EDITOR,
                project_id=project_id,
                document_id=document_id,
                label=document.display_name,
                subtitle=path_text,
                status="DIRTY" if document.dirty else "READY",
                keywords=("文档", "蓝图", "document", "blueprint", project.name),
            )
        )
        for instance in sorted(
            list(getattr(project, "subblueprint_instances", []) or []),
            key=lambda item: str(getattr(item, "instance_id", "")),
        ):
            instance_id = str(getattr(instance, "instance_id", "") or "")
            if not instance_id:
                continue
            definition_ref = str(getattr(instance, "definition_ref", "") or "")
            targets.append(
                _target(
                    target_id=f"global:instance:{document_id}:{instance_id}",
                    kind=QuickSwitchKind.INSTANCE,
                    route=QuickSwitchRoute.INSTANCE_EDITOR,
                    project_id=project_id,
                    document_id=document_id,
                    module_id=instance_id,
                    label=instance_id,
                    subtitle=f"{document.display_name} · {definition_ref or '子蓝图实例'}",
                    keywords=("实例", "子蓝图", "instance", "subblueprint", definition_ref),
                )
            )
        for node in sorted(project.nodes, key=lambda item: str(item.id)):
            targets.append(
                _target(
                    target_id=f"global:node:{document_id}:{node.id}",
                    kind=QuickSwitchKind.NODE,
                    route=QuickSwitchRoute.NODE_EDITOR,
                    project_id=project_id,
                    document_id=document_id,
                    node_id=str(node.id),
                    label=str(node.title or node.id),
                    subtitle=f"{document.display_name} · {node.spec}",
                    keywords=(node.id, node.spec, node.note, "节点", "node"),
                )
            )
        for resource in sorted(project.resources, key=lambda item: str(item.id)):
            targets.append(
                _target(
                    target_id=f"global:resource:{document_id}:{resource.id}",
                    kind=QuickSwitchKind.RESOURCE,
                    route=QuickSwitchRoute.RESOURCE_PANEL,
                    project_id=project_id,
                    document_id=document_id,
                    resource_id=str(resource.id),
                    label=str(resource.name or resource.id),
                    subtitle=f"{document.display_name} · {resource.resource_type}",
                    keywords=(resource.id, resource.resource_type, resource.note, "资源", "resource"),
                )
            )
        view = views.get(document_id)
        if view is not None and str(getattr(view, "run_id", "") or ""):
            run_id = str(view.run_id)
            lifecycle = str(view.lifecycle_state or "UNKNOWN")
            targets.append(
                _target(
                    target_id=f"global:run:{document_id}:{run_id}",
                    kind=QuickSwitchKind.RUN_STATUS,
                    route=QuickSwitchRoute.RUNTIME_DEBUG,
                    project_id=project_id,
                    document_id=document_id,
                    run_id=run_id,
                    label=f"运行：{lifecycle}",
                    subtitle=f"{document.display_name} · {run_id}",
                    status=lifecycle,
                    keywords=("运行", "trace", "topology", "result", "receipt", view.terminal_reason),
                    favorite_eligible=False,
                )
            )
            if lifecycle == "FAILED":
                targets.append(
                    _target(
                        target_id=f"global:failure:{document_id}:{run_id}",
                        kind=QuickSwitchKind.FAILURE,
                        route=QuickSwitchRoute.FAILURE_DETAIL,
                        project_id=project_id,
                        document_id=document_id,
                        run_id=run_id,
                        label="运行失败",
                        subtitle=f"{document.display_name} · {view.terminal_reason or run_id}",
                        status=lifecycle,
                        keywords=("失败", "错误", "failure", "failed", view.terminal_reason),
                        favorite_eligible=False,
                    )
                )

    for panel_key, label in sorted(dict(panel_labels or {}).items()):
        targets.append(
            _target(
                target_id=f"global:panel:{panel_key}",
                kind=QuickSwitchKind.PANEL,
                route=QuickSwitchRoute.PANEL,
                project_id="",
                document_id="",
                label=str(label or panel_key),
                subtitle="工作台面板",
                panel_key=str(panel_key),
                keywords=("窗口", "面板", "panel", "window", panel_key),
                favorite_eligible=False,
            )
        )

    unique = {item.target_id: item for item in targets}
    ordered = tuple(
        unique[key]
        for key in sorted(
            unique,
            key=lambda key: (
                unique[key].kind.value,
                unique[key].document_id,
                unique[key].label.casefold(),
                key,
            ),
        )
    )
    return QuickSwitchCatalog(
        schema="canvas_global_search_v0_1",
        contract="graphcanvas_documents_instances_nodes_resources_runtime_and_panels_search_v0_1",
        revision=int(revision),
        targets=ordered,
    )


__all__ = [
    "PROJECT_QUICK_SWITCHER_SCHEMA",
    "PROJECT_QUICK_SWITCHER_CONTRACT",
    "QuickSwitchKind",
    "QuickSwitchRoute",
    "QuickSwitchTarget",
    "QuickSwitchCatalog",
    "QuickSwitchSearchResult",
    "FavoriteIdentitySnapshot",
    "FavoriteIdentityStore",
    "build_quick_switch_catalog",
    "build_canvas_global_search_catalog",
    "apply_favorites",
    "search_quick_switch_catalog",
    "target_by_id",
]
