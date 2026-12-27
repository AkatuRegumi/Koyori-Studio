from __future__ import annotations

from dataclasses import dataclass

from .workspace_lifecycle import WorkspaceMode

SAME_SPACE_MODE_SCHEMA = "same_space_workspace_mode_projection_v0_1"
SAME_SPACE_MODE_CONTRACT = (
    "one_active_blueprint_graphcanvas_preserved_document_view_selection_with_mode_scoped_"
    "permissions_overlays_and_canonical_run_controls_v0_1"
)


@dataclass(frozen=True, slots=True)
class SameSpaceModeProjection:
    schema: str
    contract: str
    mode: WorkspaceMode
    runtime_active: bool
    run_document_id: str
    active_document_id: str
    run_id: str
    plan_identity: str
    running_document_active: bool
    scene_host: str
    preserve_route: bool
    preserve_camera: bool
    preserve_focus: bool
    preserve_selection: bool
    show_editing_relations: bool
    show_runtime_paths: bool
    show_failure_diagnostics: bool
    workspace_structure_authoring_enabled: bool
    workspace_layout_authoring_enabled: bool
    module_layout_authoring_enabled: bool
    other_project_editing_enabled: bool
    current_run_project_non_destructive_editing_enabled: bool
    current_run_project_destructive_editing_enabled: bool
    changes_apply_next_run: bool
    run_controls_via_canonical_entry_only: bool
    status_label: str
    detail: str

    @property
    def running_project_is_current(self) -> bool:
        return bool(
            self.runtime_active
            and self.run_document_id
            and self.run_document_id == self.active_document_id
        )


def resolve_same_space_mode_projection(
    mode: WorkspaceMode | str,
    *,
    runtime_active: bool,
    run_document_id: str = "",
    active_document_id: str = "",
    formal_workspace: bool = False,
    run_id: str = "",
    plan_identity: str = "",
) -> SameSpaceModeProjection:
    resolved = mode if isinstance(mode, WorkspaceMode) else WorkspaceMode(str(mode))
    runtime_active = bool(runtime_active)
    run_document_id = str(run_document_id or "")
    active_document_id = str(active_document_id or "")
    run_id = str(run_id or "")
    plan_identity = str(plan_identity or "")
    running_document_active = bool(
        runtime_active
        and run_document_id
        and run_document_id == active_document_id
    )

    if resolved is WorkspaceMode.RUN:
        show_editing_relations = False
        show_runtime_paths = True
        show_failure_diagnostics = False
        status_label = "RUN · 运行事实"
        detail = (
            "同一活动 Blueprint 画布持续显示；运行使用固定 plan_identity。"
            "可导航、编辑其他项目并移动工作区单元；当前运行项目的非破坏性修改应用于下次运行。"
        )
    elif resolved is WorkspaceMode.DEBUG:
        show_editing_relations = True
        show_runtime_paths = True
        show_failure_diagnostics = True
        status_label = "DEBUG · 因果与故障"
        detail = (
            "同一活动 Blueprint 画布配合 Trace、Topology、Evidence 与故障面板；"
            "不创建空间 Overlay，也不改变活动文档、视口或 selection。"
        )
    else:
        show_editing_relations = True
        show_runtime_paths = False
        show_failure_diagnostics = False
        status_label = "EDIT · 编辑关系"
        detail = (
            "活动 Blueprint 画布显示节点与编辑关系。运行仍由 canonical application entry 控制，"
            "模式切换不重置当前空间上下文。"
        )

    workspace_layout_authoring = bool(
        formal_workspace and resolved in {WorkspaceMode.EDIT, WorkspaceMode.RUN}
    )
    # Module positions belong to the active Blueprint/project editing document, not
    # to Workspace membership.  A deterministic ephemeral project space therefore
    # remains authorable in EDIT/RUN even though project-cell layout must fail closed
    # until a formal Workspace exists.
    module_layout_authoring = bool(
        resolved in {WorkspaceMode.EDIT, WorkspaceMode.RUN}
    )
    structure_authoring = bool(formal_workspace and resolved is WorkspaceMode.EDIT)
    current_non_destructive = bool(
        running_document_active and resolved in {WorkspaceMode.EDIT, WorkspaceMode.RUN}
    )

    return SameSpaceModeProjection(
        schema=SAME_SPACE_MODE_SCHEMA,
        contract=SAME_SPACE_MODE_CONTRACT,
        mode=resolved,
        runtime_active=runtime_active,
        run_document_id=run_document_id,
        active_document_id=active_document_id,
        run_id=run_id,
        plan_identity=plan_identity,
        running_document_active=running_document_active,
        scene_host="BlueprintCanvasView",
        preserve_route=True,
        preserve_camera=True,
        preserve_focus=True,
        preserve_selection=True,
        show_editing_relations=show_editing_relations,
        show_runtime_paths=show_runtime_paths,
        show_failure_diagnostics=show_failure_diagnostics,
        workspace_structure_authoring_enabled=structure_authoring,
        workspace_layout_authoring_enabled=workspace_layout_authoring,
        module_layout_authoring_enabled=module_layout_authoring,
        other_project_editing_enabled=True,
        current_run_project_non_destructive_editing_enabled=current_non_destructive,
        current_run_project_destructive_editing_enabled=not runtime_active,
        changes_apply_next_run=current_non_destructive,
        run_controls_via_canonical_entry_only=True,
        status_label=status_label,
        detail=detail,
    )
