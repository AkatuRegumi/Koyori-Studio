from __future__ import annotations

from dataclasses import dataclass, replace
import re
from typing import Any, Callable, Iterable, Mapping, Sequence, TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from automation_studio.blueprint_v2.models import BlueprintV2Project

PROJECT_MODULE_LEGACY_SCHEMA = "automation_studio_project_modules_v1"
PROJECT_MODULE_LEGACY_SCHEMA_VERSION = 1
PROJECT_MODULE_SCHEMA = "automation_studio_project_modules_v2"
PROJECT_MODULE_SCHEMA_VERSION = 2
PROJECT_MODULE_SUPPORTED_SCHEMA_IDENTITIES = frozenset(
    {
        (PROJECT_MODULE_LEGACY_SCHEMA, PROJECT_MODULE_LEGACY_SCHEMA_VERSION),
        (PROJECT_MODULE_SCHEMA, PROJECT_MODULE_SCHEMA_VERSION),
    }
)
PROJECT_MODULE_INSTANCE_PROJECTION_CONTRACT = (
    "project_module_role_metadata_projects_one_exact_canonical_subblueprint_instance_v0_1"
)
PROJECT_MODULE_MIGRATION_META_KEY = "project_module_instance_projection_migration"
PROJECT_MODULE_AUTHORING_CONTRACT = (
    "saved_project_owned_stable_validated_module_definition_and_persistence_v0_1"
)
PROJECT_MODULE_NODE_ASSOCIATION_UI_KEY = "project_module_id"

MODULE_KIND_ORCHESTRATOR = "orchestrator"
MODULE_KIND_MOVEMENT = "movement"
MODULE_KIND_COMBAT = "combat"
MODULE_KIND_ITEMS = "items"
MODULE_KIND_MENU = "menu"
MODULE_KIND_RECOVERY = "recovery"
MODULE_KIND_OBSERVERS = "observers"
MODULE_KIND_CONTROL_CONFIG = "control_config"
MODULE_KIND_MODEL_RESOURCES = "model_resources"
MODULE_KIND_RUN_RECORDS = "run_records"

PROJECT_MODULE_KINDS: tuple[str, ...] = (
    MODULE_KIND_ORCHESTRATOR,
    MODULE_KIND_MOVEMENT,
    MODULE_KIND_COMBAT,
    MODULE_KIND_ITEMS,
    MODULE_KIND_MENU,
    MODULE_KIND_RECOVERY,
    MODULE_KIND_OBSERVERS,
    MODULE_KIND_CONTROL_CONFIG,
    MODULE_KIND_MODEL_RESOURCES,
    MODULE_KIND_RUN_RECORDS,
)

EDITOR_TARGET_BLUEPRINT = "blueprint_editor"
EDITOR_TARGET_WATCHERS = "global_watcher_panel"
EDITOR_TARGET_RESOURCES = "resource_panel"
EDITOR_TARGET_RUNTIME_DEBUG = "runtime_debug_panel"
EDITOR_TARGET_PROJECT_DIAGNOSTICS = "project_diagnostics_panel"
PROJECT_MODULE_EDITOR_TARGETS: tuple[str, ...] = (
    EDITOR_TARGET_BLUEPRINT,
    EDITOR_TARGET_WATCHERS,
    EDITOR_TARGET_RESOURCES,
    EDITOR_TARGET_RUNTIME_DEBUG,
    EDITOR_TARGET_PROJECT_DIAGNOSTICS,
)

PROJECT_MODULE_TOP_LEVEL_KEYS: tuple[str, ...] = (
    "project_module_schema",
    "project_module_schema_version",
    "project_modules",
)

_MODULE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,127}$")
_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


@dataclass(frozen=True, slots=True)
class ProjectModuleTargetBinding:
    editor_target: str
    blueprint_ref: str = ""
    resource_ref: str = ""

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "ProjectModuleTargetBinding":
        data = dict(payload or {})
        return cls(
            editor_target=str(data.get("editor_target", "") or "").strip(),
            blueprint_ref=str(data.get("blueprint_ref", "") or "").strip(),
            resource_ref=str(data.get("resource_ref", "") or "").strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"editor_target": self.editor_target}
        if self.blueprint_ref:
            data["blueprint_ref"] = self.blueprint_ref
        if self.resource_ref:
            data["resource_ref"] = self.resource_ref
        return data


@dataclass(frozen=True, slots=True)
class ProjectModuleDefinition:
    module_id: str
    module_kind: str
    display_name: str
    description: str
    editor_label: str
    target: ProjectModuleTargetBinding
    display_order: int = 0
    blueprint_instance_id: str = ""
    color_token: str = ""
    diagnostic_tags: tuple[str, ...] = ()
    resource_categories: tuple[str, ...] = ()

    @property
    def is_instance_projection(self) -> bool:
        return bool(self.blueprint_instance_id)

    @property
    def authoring_kind(self) -> str:
        return "canonical_instance_projection" if self.is_instance_projection else "unbound_role_template"

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProjectModuleDefinition":
        data = dict(payload or {})
        forbidden_topology_fields = tuple(
            key
            for key in (
                "nodes",
                "node_ids",
                "owned_node_ids",
                "member_node_ids",
                "ports",
                "edges",
                "owned_edges",
            )
            if key in data and data.get(key) not in (None, [], {}, ())
        )
        if forbidden_topology_fields:
            raise ValueError(
                "PROJECT_MODULE_DUPLICATE_TOPOLOGY_FIELD: "
                + ",".join(forbidden_topology_fields)
            )
        target_payload = data.get("target")
        if not isinstance(target_payload, Mapping):
            # Forward-compatible parser for the earliest draft shape.
            target_payload = {
                "editor_target": data.get("editor_target", ""),
                "blueprint_ref": data.get("blueprint_ref", ""),
                "resource_ref": data.get("resource_ref", ""),
            }
        return cls(
            module_id=str(data.get("module_id", "") or "").strip(),
            module_kind=str(data.get("module_kind", "") or "").strip(),
            display_name=str(data.get("display_name", "") or "").strip(),
            description=str(data.get("description", "") or "").strip(),
            editor_label=str(data.get("editor_label", "") or "").strip(),
            target=ProjectModuleTargetBinding.from_dict(target_payload),
            display_order=int(data.get("display_order", 0) or 0),
            blueprint_instance_id=str(
                data.get("blueprint_instance_id", data.get("instance_id", "")) or ""
            ).strip(),
            color_token=str(data.get("color_token", data.get("color", "")) or "").strip(),
            diagnostic_tags=tuple(
                str(item).strip()
                for item in (data.get("diagnostic_tags", []) or [])
                if str(item).strip()
            ),
            resource_categories=tuple(
                str(item).strip()
                for item in (data.get("resource_categories", []) or [])
                if str(item).strip()
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        data = {
            "module_id": self.module_id,
            "module_kind": self.module_kind,
            "display_name": self.display_name,
            "description": self.description,
            "editor_label": self.editor_label,
            "target": self.target.to_dict(),
            "display_order": int(self.display_order),
        }
        if self.blueprint_instance_id:
            data["blueprint_instance_id"] = self.blueprint_instance_id
        if self.color_token:
            data["color_token"] = self.color_token
        if self.diagnostic_tags:
            data["diagnostic_tags"] = list(self.diagnostic_tags)
        if self.resource_categories:
            data["resource_categories"] = list(self.resource_categories)
        return data


@dataclass(frozen=True, slots=True)
class ProjectModuleInstanceProjection:
    module_id: str
    blueprint_instance_id: str
    module_kind: str
    display_name: str
    description: str
    editor_label: str
    color_token: str
    diagnostic_tags: tuple[str, ...]
    resource_categories: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProjectModuleInstanceMigrationSummary:
    source_schema: str
    source_version: int
    target_schema: str
    target_version: int
    migrated_module_ids: tuple[str, ...] = ()
    unresolved_module_ids: tuple[str, ...] = ()
    ambiguous_module_ids: tuple[str, ...] = ()
    legacy_node_association_count: int = 0
    execution_topology_source: str = "subblueprint_instances"
    legacy_node_associations_frozen: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_schema": self.source_schema,
            "source_version": self.source_version,
            "target_schema": self.target_schema,
            "target_version": self.target_version,
            "migrated_module_ids": list(self.migrated_module_ids),
            "unresolved_module_ids": list(self.unresolved_module_ids),
            "ambiguous_module_ids": list(self.ambiguous_module_ids),
            "legacy_node_association_count": self.legacy_node_association_count,
            "execution_topology_source": self.execution_topology_source,
            "legacy_node_associations_frozen": self.legacy_node_associations_frozen,
        }


@dataclass(frozen=True, slots=True)
class ProjectModuleValidationIssue:
    code: str
    message: str
    module_id: str = ""
    reference_ids: tuple[str, ...] = ()


class ProjectModuleValidationError(ValueError):
    def __init__(self, issues: Sequence[ProjectModuleValidationIssue]) -> None:
        self.issues = tuple(issues)
        detail = "; ".join(f"{item.code}: {item.message}" for item in self.issues)
        super().__init__(detail or "invalid project module definitions")


class ProjectModuleReferenceError(ValueError):
    def __init__(self, module_id: str, reference_ids: Iterable[str]) -> None:
        self.module_id = str(module_id)
        self.reference_ids = tuple(sorted({str(item) for item in reference_ids if str(item)}))
        super().__init__(
            f"PROJECT_MODULE_REFERENCED: {self.module_id}; references={','.join(self.reference_ids)}"
        )


def _default_definition(
    module_id: str,
    module_kind: str,
    display_name: str,
    description: str,
    editor_target: str,
    editor_label: str,
    display_order: int,
) -> ProjectModuleDefinition:
    return ProjectModuleDefinition(
        module_id=module_id,
        module_kind=module_kind,
        display_name=display_name,
        description=description,
        editor_label=editor_label,
        target=ProjectModuleTargetBinding(editor_target=editor_target),
        display_order=display_order,
    )


DEFAULT_PROJECT_MODULE_DEFINITIONS: tuple[ProjectModuleDefinition, ...] = (
    _default_definition(
        MODULE_KIND_ORCHESTRATOR,
        MODULE_KIND_ORCHESTRATOR,
        "总控",
        "编辑总控内部高层 Goal、Module Reference、Capability Invocation 与任务生命周期。",
        EDITOR_TARGET_BLUEPRINT,
        "Task Flow",
        10,
    ),
    _default_definition(
        MODULE_KIND_MOVEMENT,
        MODULE_KIND_MOVEMENT,
        "移动",
        "进入现有蓝图编辑器，编辑 MoveTo 与移动控制能力。",
        EDITOR_TARGET_BLUEPRINT,
        "蓝图编辑器",
        20,
    ),
    _default_definition(
        MODULE_KIND_COMBAT,
        MODULE_KIND_COMBAT,
        "战斗",
        "进入现有蓝图编辑器，编辑战斗目标与动作组合。",
        EDITOR_TARGET_BLUEPRINT,
        "蓝图编辑器",
        30,
    ),
    _default_definition(
        MODULE_KIND_ITEMS,
        MODULE_KIND_ITEMS,
        "道具 / 吃药",
        "进入现有蓝图编辑器，编辑道具使用与后验确认。",
        EDITOR_TARGET_BLUEPRINT,
        "蓝图编辑器",
        40,
    ),
    _default_definition(
        MODULE_KIND_MENU,
        MODULE_KIND_MENU,
        "菜单",
        "进入现有蓝图编辑器，编辑菜单与界面交互能力。",
        EDITOR_TARGET_BLUEPRINT,
        "蓝图编辑器",
        50,
    ),
    _default_definition(
        MODULE_KIND_RECOVERY,
        MODULE_KIND_RECOVERY,
        "恢复 / 脱离卡死",
        "进入现有蓝图编辑器，编辑恢复策略与失败路径。",
        EDITOR_TARGET_BLUEPRINT,
        "蓝图编辑器",
        60,
    ),
    _default_definition(
        MODULE_KIND_OBSERVERS,
        MODULE_KIND_OBSERVERS,
        "观察器配置",
        "打开现有全局监视器与感知配置入口。",
        EDITOR_TARGET_WATCHERS,
        "观察器面板",
        70,
    ),
    _default_definition(
        MODULE_KIND_CONTROL_CONFIG,
        MODULE_KIND_CONTROL_CONFIG,
        "控制配置",
        "打开现有资源面板，维护语义控制与键位资源。",
        EDITOR_TARGET_RESOURCES,
        "资源面板",
        80,
    ),
    _default_definition(
        MODULE_KIND_MODEL_RESOURCES,
        MODULE_KIND_MODEL_RESOURCES,
        "模型与资源",
        "打开现有资源面板，查看模型、模板与项目资源。",
        EDITOR_TARGET_RESOURCES,
        "资源面板",
        90,
    ),
    _default_definition(
        MODULE_KIND_RUN_RECORDS,
        MODULE_KIND_RUN_RECORDS,
        "运行记录 / 调试证据",
        "打开现有调试中心，查看只读运行事实与证据。",
        EDITOR_TARGET_RUNTIME_DEBUG,
        "运行调试面板",
        100,
    ),
)


def default_project_module_definitions() -> tuple[ProjectModuleDefinition, ...]:
    return tuple(DEFAULT_PROJECT_MODULE_DEFINITIONS)


def has_explicit_project_module_definitions(project: Any) -> bool:
    """Return whether the saved project owns an explicit module collection.

    The schema/version marker is required to distinguish an intentionally empty
    collection from a legacy project that has not materialized authoring metadata.
    Non-empty rows are also treated as explicit for safe in-memory construction.
    """

    rows = tuple(getattr(project, "project_modules", ()) or ())
    if rows:
        return True
    return (
        str(getattr(project, "project_module_schema", "") or ""),
        int(getattr(project, "project_module_schema_version", 0) or 0),
    ) in PROJECT_MODULE_SUPPORTED_SCHEMA_IDENTITIES


def validate_project_module_definitions(
    definitions: Iterable[ProjectModuleDefinition],
) -> tuple[ProjectModuleValidationIssue, ...]:
    rows = tuple(definitions)
    issues: list[ProjectModuleValidationIssue] = []
    seen: set[str] = set()
    for definition in rows:
        module_id = str(definition.module_id or "").strip()
        if not _MODULE_ID_RE.fullmatch(module_id):
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_ID_INVALID",
                    "module_id must be a stable ASCII identifier beginning with a letter",
                    module_id,
                )
            )
        if module_id in seen:
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_ID_DUPLICATE",
                    "module_id must be unique within one saved project",
                    module_id,
                )
            )
        seen.add(module_id)
        if definition.module_kind not in PROJECT_MODULE_KINDS:
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_KIND_INVALID",
                    f"unsupported module_kind={definition.module_kind!r}",
                    module_id,
                )
            )
        if not definition.display_name or len(definition.display_name) > 120:
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_DISPLAY_NAME_INVALID",
                    "display_name must contain 1..120 characters",
                    module_id,
                )
            )
        if not definition.editor_label or len(definition.editor_label) > 120:
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_EDITOR_LABEL_INVALID",
                    "editor_label must contain 1..120 characters",
                    module_id,
                )
            )
        if definition.target.editor_target not in PROJECT_MODULE_EDITOR_TARGETS:
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_TARGET_INVALID",
                    f"unsupported editor_target={definition.target.editor_target!r}",
                    module_id,
                )
            )
        if definition.target.blueprint_ref and definition.target.resource_ref:
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_TARGET_AMBIGUOUS",
                    "blueprint_ref and resource_ref cannot both be set",
                    module_id,
                )
            )
        if definition.blueprint_instance_id and not _INSTANCE_ID_RE.fullmatch(
            definition.blueprint_instance_id
        ):
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_INSTANCE_ID_INVALID",
                    "blueprint_instance_id must be a stable ASCII identifier",
                    module_id,
                )
            )
        if len(set(definition.diagnostic_tags)) != len(definition.diagnostic_tags):
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_DIAGNOSTIC_TAG_DUPLICATE",
                    "diagnostic_tags must not contain duplicates",
                    module_id,
                )
            )
        if len(set(definition.resource_categories)) != len(definition.resource_categories):
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_RESOURCE_CATEGORY_DUPLICATE",
                    "resource_categories must not contain duplicates",
                    module_id,
                )
            )
        if int(definition.display_order) < 0:
            issues.append(
                ProjectModuleValidationIssue(
                    "PROJECT_MODULE_DISPLAY_ORDER_INVALID",
                    "display_order must be non-negative",
                    module_id,
                )
            )
    return tuple(issues)


def require_valid_project_module_definitions(
    definitions: Iterable[ProjectModuleDefinition],
) -> tuple[ProjectModuleDefinition, ...]:
    rows = tuple(definitions)
    issues = validate_project_module_definitions(rows)
    if issues:
        raise ProjectModuleValidationError(issues)
    return rows


def parse_project_module_definitions(
    payloads: Iterable[Mapping[str, Any]],
) -> list[ProjectModuleDefinition]:
    rows = [ProjectModuleDefinition.from_dict(item) for item in payloads]
    require_valid_project_module_definitions(rows)
    return rows


def _module_instance_candidates(project: Any, definition: ProjectModuleDefinition) -> tuple[str, ...]:
    instances = tuple(getattr(project, "subblueprint_instances", ()) or ())
    if definition.blueprint_instance_id:
        return (definition.blueprint_instance_id,)
    candidates: set[str] = set()
    refs = {
        str(item.id): str(item.path or "").replace("\\", "/")
        for item in tuple(getattr(project, "subblueprints", ()) or ())
    }
    if definition.target.blueprint_ref:
        target_ref = definition.target.blueprint_ref.replace("\\", "/")
        candidates.update(
            str(item.instance_id)
            for item in instances
            if (
                str(getattr(item, "definition_ref", "") or "").strip()
                == target_ref
                or refs.get(str(getattr(item, "definition_ref", "") or ""), "")
                == target_ref
            )
        )
    candidates.update(
        str(item.instance_id)
        for item in instances
        if str(getattr(item, "instance_id", "") or "").strip() == definition.module_id
    )
    for item in instances:
        metadata = dict(getattr(item, "semantic_role_metadata", {}) or {})
        legacy_module_id = str(
            metadata.get("project_module_id", metadata.get("module_id", "")) or ""
        ).strip()
        if legacy_module_id == definition.module_id:
            candidates.add(str(item.instance_id))
    return tuple(sorted(item for item in candidates if item))


def migrate_project_modules_to_instance_projection(
    project: Any,
    *,
    source_schema: str = "",
    source_version: int = 0,
) -> ProjectModuleInstanceMigrationSummary:
    rows = list(getattr(project, "project_modules", ()) or ())
    if not rows and not has_explicit_project_module_definitions(project):
        return ProjectModuleInstanceMigrationSummary(
            source_schema=source_schema,
            source_version=source_version,
            target_schema="",
            target_version=0,
        )
    migrated: list[str] = []
    unresolved: list[str] = []
    ambiguous: list[str] = []
    next_rows: list[ProjectModuleDefinition] = []
    for definition in rows:
        candidates = _module_instance_candidates(project, definition)
        if definition.blueprint_instance_id:
            next_rows.append(definition)
            continue
        if len(candidates) == 1:
            next_rows.append(replace(definition, blueprint_instance_id=candidates[0]))
            migrated.append(definition.module_id)
        else:
            next_rows.append(definition)
            if candidates:
                ambiguous.append(definition.module_id)
            elif definition.target.blueprint_ref:
                unresolved.append(definition.module_id)

    legacy_count = sum(
        1
        for node in tuple(getattr(project, "nodes", ()) or ())
        if project_module_id_for_node(node)
    )
    project.project_modules = next_rows
    project.project_module_schema = PROJECT_MODULE_SCHEMA
    project.project_module_schema_version = PROJECT_MODULE_SCHEMA_VERSION
    summary = ProjectModuleInstanceMigrationSummary(
        source_schema=source_schema,
        source_version=int(source_version or 0),
        target_schema=PROJECT_MODULE_SCHEMA,
        target_version=PROJECT_MODULE_SCHEMA_VERSION,
        migrated_module_ids=tuple(sorted(migrated)),
        unresolved_module_ids=tuple(sorted(unresolved)),
        ambiguous_module_ids=tuple(sorted(ambiguous)),
        legacy_node_association_count=legacy_count,
    )
    # Keep migration evidence transient. Project module metadata is editing-only and
    # must not perturb runtime/product identity through the serialized project meta.
    setattr(project, "_project_module_instance_migration_summary", summary)
    return summary


def project_module_instance_migration_summary(
    project: Any,
) -> ProjectModuleInstanceMigrationSummary | None:
    value = getattr(project, "_project_module_instance_migration_summary", None)
    return value if isinstance(value, ProjectModuleInstanceMigrationSummary) else None


def project_module_instance_projections(
    project: Any,
) -> tuple[ProjectModuleInstanceProjection, ...]:
    instances = {
        str(item.instance_id): item
        for item in tuple(getattr(project, "subblueprint_instances", ()) or ())
    }
    projections: list[ProjectModuleInstanceProjection] = []
    for definition in effective_project_modules(project):
        instance_id = definition.blueprint_instance_id
        if not instance_id or instance_id not in instances:
            continue
        projections.append(
            ProjectModuleInstanceProjection(
                module_id=definition.module_id,
                blueprint_instance_id=instance_id,
                module_kind=definition.module_kind,
                display_name=definition.display_name,
                description=definition.description,
                editor_label=definition.editor_label,
                color_token=definition.color_token,
                diagnostic_tags=definition.diagnostic_tags,
                resource_categories=definition.resource_categories,
            )
        )
    return tuple(projections)


def effective_project_modules(project: Any) -> tuple[ProjectModuleDefinition, ...]:
    explicit = tuple(getattr(project, "project_modules", ()) or ())
    rows = explicit if has_explicit_project_module_definitions(project) else DEFAULT_PROJECT_MODULE_DEFINITIONS
    require_valid_project_module_definitions(rows)
    return tuple(sorted(rows, key=lambda item: (int(item.display_order), item.module_id)))


def materialize_default_project_modules(project: Any) -> tuple[ProjectModuleDefinition, ...]:
    explicit = tuple(getattr(project, "project_modules", ()) or ())
    if has_explicit_project_module_definitions(project):
        rows = require_valid_project_module_definitions(explicit)
    else:
        rows = tuple(DEFAULT_PROJECT_MODULE_DEFINITIONS)
        project.project_module_schema = PROJECT_MODULE_SCHEMA
        project.project_module_schema_version = PROJECT_MODULE_SCHEMA_VERSION
        project.project_modules = list(rows)
    return tuple(rows)


def find_project_module_references(project: Any, module_id: str) -> tuple[str, ...]:
    target = str(module_id or "").strip()
    if not target:
        return ()
    # Import only the editing protocol identifier. No Runner or RuntimePlan is used.
    from automation_studio.nodes.task_flow import TASK_MODULE_REFERENCE_SPEC_ID

    references: list[str] = []
    for node in tuple(getattr(project, "nodes", ()) or ()):
        if project_module_id_for_node(node) == target:
            references.append(str(getattr(node, "id", "") or ""))
            continue
        if str(getattr(node, "spec", "") or "") != TASK_MODULE_REFERENCE_SPEC_ID:
            continue
        params = dict(getattr(node, "params", {}) or {})
        referenced = str(params.get("module_id", "") or params.get("module_kind", "") or "").strip()
        if referenced == target:
            references.append(str(getattr(node, "id", "") or ""))
    return tuple(sorted({item for item in references if item}))


def project_module_id_for_node(node: Any) -> str:
    """Read one legacy node membership association for migration/compatibility.

    ``node.ui`` and the params fallback are ignored by RuntimePlan.  New authoring
    must bind ProjectModule metadata to ``SubBlueprintInstance.instance_id`` through
    ``blueprint_instance_id`` rather than writing node membership.
    """

    ui = dict(getattr(node, "ui", {}) or {})
    associated = str(
        ui.get(PROJECT_MODULE_NODE_ASSOCIATION_UI_KEY, "") or ""
    ).strip()
    if associated:
        return associated
    return str(
        dict(getattr(node, "params", {}) or {}).get("module_id", "") or ""
    ).strip()


def validate_project_module_bindings(project: Any) -> tuple[str, ...]:
    errors: list[str] = []
    explicit = tuple(getattr(project, "project_modules", ()) or ())
    if has_explicit_project_module_definitions(project):
        schema_identity = (
            str(getattr(project, "project_module_schema", "") or ""),
            int(getattr(project, "project_module_schema_version", 0) or 0),
        )
        if schema_identity != (PROJECT_MODULE_SCHEMA, PROJECT_MODULE_SCHEMA_VERSION):
            errors.append(
                "PROJECT_MODULE_SCHEMA_UNSUPPORTED: "
                f"schema={schema_identity[0]!r} version={schema_identity[1]!r}"
            )
    for issue in validate_project_module_definitions(explicit):
        errors.append(f"{issue.code}: {issue.module_id}: {issue.message}")

    definitions = {item.module_id: item for item in effective_project_modules(project)}
    instances = {
        str(item.instance_id): item
        for item in tuple(getattr(project, "subblueprint_instances", ()) or ())
    }
    bound_instances: dict[str, str] = {}
    for definition in definitions.values():
        instance_id = definition.blueprint_instance_id
        if not instance_id:
            continue
        instance = instances.get(instance_id)
        if instance is None:
            errors.append(
                "PROJECT_MODULE_INSTANCE_MISSING: "
                f"module_id={definition.module_id} instance_id={instance_id}"
            )
            continue
        previous = bound_instances.get(instance_id)
        if previous is not None and previous != definition.module_id:
            errors.append(
                "PROJECT_MODULE_INSTANCE_BINDING_DUPLICATE: "
                f"instance_id={instance_id} modules={previous},{definition.module_id}"
            )
        else:
            bound_instances[instance_id] = definition.module_id
        if definition.target.blueprint_ref:
            refs = {
                str(item.id): str(item.path or "").replace("\\", "/")
                for item in tuple(getattr(project, "subblueprints", ()) or ())
            }
            target_ref = definition.target.blueprint_ref.replace("\\", "/")
            instance_definition_ref = str(
                getattr(instance, "definition_ref", "") or ""
            ).strip()
            instance_path_ref = refs.get(instance_definition_ref, "")
            if target_ref not in {instance_definition_ref, instance_path_ref}:
                errors.append(
                    "PROJECT_MODULE_BLUEPRINT_REF_INSTANCE_MISMATCH: "
                    f"module_id={definition.module_id} instance_id={instance_id}"
                )

    from automation_studio.nodes.task_flow import TASK_MODULE_REFERENCE_SPEC_ID

    for node in tuple(getattr(project, "nodes", ()) or ()):
        if str(getattr(node, "spec", "") or "") != TASK_MODULE_REFERENCE_SPEC_ID:
            continue
        params = dict(getattr(node, "params", {}) or {})
        module_id = str(params.get("module_id", "") or params.get("module_kind", "") or "").strip()
        module_kind = str(params.get("module_kind", "") or "").strip()
        definition = definitions.get(module_id)
        if definition is None:
            errors.append(
                f"PROJECT_MODULE_REFERENCE_MISSING: node={getattr(node, 'id', '')} module_id={module_id}"
            )
            continue
        if module_kind and definition.module_kind != module_kind:
            errors.append(
                "PROJECT_MODULE_REFERENCE_KIND_MISMATCH: "
                f"node={getattr(node, 'id', '')} module_id={module_id} "
                f"expected={definition.module_kind} actual={module_kind}"
            )
    return tuple(errors)


def strip_project_module_authoring_metadata(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Remove editing-only module authoring fields from runtime protocol identity."""

    normalized = dict(payload)
    for key in PROJECT_MODULE_TOP_LEVEL_KEYS:
        normalized.pop(key, None)
    from automation_studio.project_spatial_layout import (
        strip_project_spatial_layout_metadata,
    )
    from automation_studio.project_editing_identity import (
        strip_project_editing_identity_metadata,
    )

    return strip_project_editing_identity_metadata(
        strip_project_spatial_layout_metadata(normalized)
    )


class ProjectModuleAuthoringService:
    """Pure editing-domain service over one BlueprintV2Project.

    It owns no Qt state, navigation state, RuntimePlan, Runner, Controller, Capture,
    InputOwnership or spatial execution semantics.
    """

    def __init__(
        self,
        project: "BlueprintV2Project",
        *,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self.project = project
        self._id_factory = id_factory or (lambda: uuid4().hex[:12])

    def snapshot(self) -> tuple[ProjectModuleDefinition, ...]:
        return effective_project_modules(self.project)

    def ensure_explicit(self) -> tuple[ProjectModuleDefinition, ...]:
        return materialize_default_project_modules(self.project)

    def associate_node(self, module_id: str, node_id: str) -> str:
        """Persist one legacy migration-only node membership association.

        Normal product authoring no longer exposes this operation.  It remains for
        historical file migration and isolated compatibility tests only.
        """

        target_module = str(module_id or "").strip()
        target_node = str(node_id or "").strip()
        self.ensure_explicit()
        if target_module not in {item.module_id for item in self.snapshot()}:
            raise KeyError(f"unknown project module_id: {target_module}")
        node = next(
            (
                item
                for item in tuple(getattr(self.project, "nodes", ()) or ())
                if str(getattr(item, "id", "") or "") == target_node
            ),
            None,
        )
        if node is None:
            raise KeyError(f"unknown Blueprint node_id: {target_node}")
        ui = dict(getattr(node, "ui", {}) or {})
        ui[PROJECT_MODULE_NODE_ASSOCIATION_UI_KEY] = target_module
        node.ui = ui
        return target_module

    def clear_node_association(self, node_id: str) -> bool:
        target_node = str(node_id or "").strip()
        node = next(
            (
                item
                for item in tuple(getattr(self.project, "nodes", ()) or ())
                if str(getattr(item, "id", "") or "") == target_node
            ),
            None,
        )
        if node is None:
            raise KeyError(f"unknown Blueprint node_id: {target_node}")
        ui = dict(getattr(node, "ui", {}) or {})
        if PROJECT_MODULE_NODE_ASSOCIATION_UI_KEY not in ui:
            return False
        ui.pop(PROJECT_MODULE_NODE_ASSOCIATION_UI_KEY, None)
        node.ui = ui
        return True

    def _commit_modules_and_layout(
        self,
        rows: Iterable[ProjectModuleDefinition],
        *,
        spatial_layout: Any | None = None,
        materialize_layout: bool = False,
    ) -> tuple[ProjectModuleDefinition, ...]:
        validated = require_valid_project_module_definitions(rows)
        layout_to_commit = spatial_layout
        if layout_to_commit is None and materialize_layout:
            from automation_studio.project_spatial_layout import (
                materialized_project_spatial_layout_snapshot,
            )

            layout_to_commit = materialized_project_spatial_layout_snapshot(self.project)
        if layout_to_commit is not None:
            from automation_studio.project_spatial_layout import (
                PROJECT_SPATIAL_LAYOUT_SCHEMA,
                PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION,
                require_valid_project_spatial_layout,
            )

            layout_to_commit = require_valid_project_spatial_layout(
                layout_to_commit,
                expected_module_ids=(item.module_id for item in validated),
            )
        self.project.project_module_schema = PROJECT_MODULE_SCHEMA
        self.project.project_module_schema_version = PROJECT_MODULE_SCHEMA_VERSION
        self.project.project_modules = list(validated)
        if layout_to_commit is not None:
            self.project.project_spatial_layout_schema = PROJECT_SPATIAL_LAYOUT_SCHEMA
            self.project.project_spatial_layout_schema_version = (
                PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION
            )
            self.project.project_spatial_layout = layout_to_commit
        return effective_project_modules(self.project)

    def _replace_all(self, rows: Iterable[ProjectModuleDefinition]) -> tuple[ProjectModuleDefinition, ...]:
        layout = None
        if getattr(self.project, "project_spatial_layout", None) is not None:
            layout = self.project.project_spatial_layout
        return self._commit_modules_and_layout(rows, spatial_layout=layout)

    def create_module(
        self,
        *,
        module_kind: str,
        display_name: str,
        target: ProjectModuleTargetBinding,
        description: str = "",
        editor_label: str = "蓝图编辑器",
        module_id: str = "",
        display_order: int | None = None,
    ) -> ProjectModuleDefinition:
        rows = list(self.snapshot())
        normalized_kind = str(module_kind or "").strip()
        candidate_id = str(module_id or "").strip()
        if not candidate_id:
            candidate_id = f"{normalized_kind}_{self._id_factory()}"
        if display_order is None:
            display_order = max((int(item.display_order) for item in rows), default=0) + 10
        created = ProjectModuleDefinition(
            module_id=candidate_id,
            module_kind=normalized_kind,
            display_name=str(display_name or "").strip(),
            description=str(description or "").strip(),
            editor_label=str(editor_label or "").strip(),
            target=target,
            display_order=int(display_order),
        )
        from automation_studio.project_spatial_layout import (
            layout_with_created_module,
            materialized_project_spatial_layout_snapshot,
        )

        current_layout = materialized_project_spatial_layout_snapshot(self.project)
        candidate_layout = layout_with_created_module(current_layout, created)
        rows.append(created)
        self._commit_modules_and_layout(rows, spatial_layout=candidate_layout)
        return created

    def update_module(
        self,
        module_id: str,
        *,
        module_kind: str | None = None,
        display_name: str | None = None,
        description: str | None = None,
        editor_label: str | None = None,
        target_binding: ProjectModuleTargetBinding | None = None,
        blueprint_instance_id: str | None = None,
        color_token: str | None = None,
        diagnostic_tags: Sequence[str] | None = None,
        resource_categories: Sequence[str] | None = None,
    ) -> ProjectModuleDefinition:
        """Atomically update one saved project-owned module definition.

        The stable ``module_id`` and ``display_order`` are intentionally preserved.
        Validation occurs once against the complete resulting collection so Qt and
        other editing surfaces never need to call private replacement helpers.
        """

        target = str(module_id or "").strip()
        rows = list(self.snapshot())
        for index, item in enumerate(rows):
            if item.module_id != target:
                continue
            updated = replace(
                item,
                module_kind=(
                    item.module_kind
                    if module_kind is None
                    else str(module_kind or "").strip()
                ),
                display_name=(
                    item.display_name
                    if display_name is None
                    else str(display_name or "").strip()
                ),
                description=(
                    item.description
                    if description is None
                    else str(description or "").strip()
                ),
                editor_label=(
                    item.editor_label
                    if editor_label is None
                    else str(editor_label or "").strip()
                ),
                target=item.target if target_binding is None else target_binding,
                blueprint_instance_id=(
                    item.blueprint_instance_id
                    if blueprint_instance_id is None
                    else str(blueprint_instance_id or "").strip()
                ),
                color_token=(
                    item.color_token if color_token is None else str(color_token or "").strip()
                ),
                diagnostic_tags=(
                    item.diagnostic_tags
                    if diagnostic_tags is None
                    else tuple(str(value).strip() for value in diagnostic_tags if str(value).strip())
                ),
                resource_categories=(
                    item.resource_categories
                    if resource_categories is None
                    else tuple(str(value).strip() for value in resource_categories if str(value).strip())
                ),
            )
            rows[index] = updated
            if updated.module_kind != item.module_kind:
                from automation_studio.project_spatial_layout import (
                    materialized_project_spatial_layout_snapshot,
                )

                current_layout = materialized_project_spatial_layout_snapshot(self.project)
                self._commit_modules_and_layout(rows, spatial_layout=current_layout)
            else:
                self._replace_all(rows)
            return updated
        raise KeyError(f"unknown project module_id: {target}")

    def rename_module(self, module_id: str, display_name: str) -> ProjectModuleDefinition:
        target = str(module_id or "").strip()
        rows = list(self.snapshot())
        for index, item in enumerate(rows):
            if item.module_id == target:
                updated = replace(item, display_name=str(display_name or "").strip())
                rows[index] = updated
                self._replace_all(rows)
                return updated
        raise KeyError(f"unknown project module_id: {target}")

    def bind_module(
        self,
        module_id: str,
        target_binding: ProjectModuleTargetBinding,
        *,
        editor_label: str | None = None,
    ) -> ProjectModuleDefinition:
        target = str(module_id or "").strip()
        rows = list(self.snapshot())
        for index, item in enumerate(rows):
            if item.module_id == target:
                updated = replace(
                    item,
                    target=target_binding,
                    editor_label=(item.editor_label if editor_label is None else str(editor_label or "").strip()),
                )
                rows[index] = updated
                self._replace_all(rows)
                return updated
        raise KeyError(f"unknown project module_id: {target}")

    def bind_blueprint_instance(
        self, module_id: str, blueprint_instance_id: str
    ) -> ProjectModuleDefinition:
        target = str(module_id or "").strip()
        instance_id = str(blueprint_instance_id or "").strip()
        instances = {
            str(item.instance_id): item
            for item in tuple(getattr(self.project, "subblueprint_instances", ()) or ())
        }
        if instance_id and instance_id not in instances:
            raise KeyError(f"unknown canonical blueprint instance_id: {instance_id}")
        rows = list(self.snapshot())
        for index, item in enumerate(rows):
            if item.module_id != target:
                continue
            updated = replace(item, blueprint_instance_id=instance_id)
            rows[index] = updated
            self._replace_all(rows)
            return updated
        raise KeyError(f"unknown project module_id: {target}")

    def migrate_instance_projection(self) -> ProjectModuleInstanceMigrationSummary:
        return migrate_project_modules_to_instance_projection(
            self.project,
            source_schema=str(getattr(self.project, "project_module_schema", "") or ""),
            source_version=int(
                getattr(self.project, "project_module_schema_version", 0) or 0
            ),
        )

    def change_module_kind(self, module_id: str, module_kind: str) -> ProjectModuleDefinition:
        target = str(module_id or "").strip()
        rows = list(self.snapshot())
        for index, item in enumerate(rows):
            if item.module_id == target:
                updated = replace(item, module_kind=str(module_kind or "").strip())
                rows[index] = updated
                if updated.module_kind != item.module_kind:
                    from automation_studio.project_spatial_layout import (
                        materialized_project_spatial_layout_snapshot,
                    )

                    current_layout = materialized_project_spatial_layout_snapshot(self.project)
                    self._commit_modules_and_layout(rows, spatial_layout=current_layout)
                else:
                    self._replace_all(rows)
                return updated
        raise KeyError(f"unknown project module_id: {target}")

    def reorder_modules(self, module_ids: Sequence[str]) -> tuple[ProjectModuleDefinition, ...]:
        rows = list(self.snapshot())
        requested = tuple(str(item or "").strip() for item in module_ids)
        existing = {item.module_id for item in rows}
        if len(requested) != len(existing) or set(requested) != existing:
            raise ValueError("reorder_modules requires every explicit module_id exactly once")
        by_id = {item.module_id: item for item in rows}
        reordered = [replace(by_id[module_id], display_order=(index + 1) * 10) for index, module_id in enumerate(requested)]
        return self._replace_all(reordered)

    def delete_module(self, module_id: str) -> ProjectModuleDefinition:
        target = str(module_id or "").strip()
        # Reference integrity is checked before legacy defaults are materialized.
        # A refused edit must be a true no-op, including the saved project shape.
        referenced_by = find_project_module_references(self.project, target)
        if referenced_by:
            raise ProjectModuleReferenceError(target, referenced_by)
        rows = list(self.snapshot())
        from automation_studio.project_spatial_layout import (
            layout_without_module,
            materialized_project_spatial_layout_snapshot,
        )

        current_layout = materialized_project_spatial_layout_snapshot(self.project)
        for index, item in enumerate(rows):
            if item.module_id == target:
                removed = rows.pop(index)
                candidate_layout = layout_without_module(current_layout, target)
                self._commit_modules_and_layout(rows, spatial_layout=candidate_layout)
                return removed
        raise KeyError(f"unknown project module_id: {target}")


__all__ = [
    "PROJECT_MODULE_LEGACY_SCHEMA",
    "PROJECT_MODULE_LEGACY_SCHEMA_VERSION",
    "PROJECT_MODULE_SCHEMA",
    "PROJECT_MODULE_SCHEMA_VERSION",
    "PROJECT_MODULE_SUPPORTED_SCHEMA_IDENTITIES",
    "PROJECT_MODULE_AUTHORING_CONTRACT",
    "PROJECT_MODULE_INSTANCE_PROJECTION_CONTRACT",
    "PROJECT_MODULE_MIGRATION_META_KEY",
    "PROJECT_MODULE_NODE_ASSOCIATION_UI_KEY",
    "PROJECT_MODULE_KINDS",
    "PROJECT_MODULE_EDITOR_TARGETS",
    "PROJECT_MODULE_TOP_LEVEL_KEYS",
    "ProjectModuleTargetBinding",
    "ProjectModuleDefinition",
    "ProjectModuleInstanceProjection",
    "ProjectModuleInstanceMigrationSummary",
    "ProjectModuleValidationIssue",
    "ProjectModuleValidationError",
    "ProjectModuleReferenceError",
    "DEFAULT_PROJECT_MODULE_DEFINITIONS",
    "default_project_module_definitions",
    "has_explicit_project_module_definitions",
    "validate_project_module_definitions",
    "require_valid_project_module_definitions",
    "parse_project_module_definitions",
    "migrate_project_modules_to_instance_projection",
    "project_module_instance_migration_summary",
    "project_module_instance_projections",
    "effective_project_modules",
    "materialize_default_project_modules",
    "find_project_module_references",
    "project_module_id_for_node",
    "validate_project_module_bindings",
    "strip_project_module_authoring_metadata",
    "ProjectModuleAuthoringService",
    "EDITOR_TARGET_BLUEPRINT",
    "EDITOR_TARGET_WATCHERS",
    "EDITOR_TARGET_RESOURCES",
    "EDITOR_TARGET_RUNTIME_DEBUG",
    "EDITOR_TARGET_PROJECT_DIAGNOSTICS",
]
