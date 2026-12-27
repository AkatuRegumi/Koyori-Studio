from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Any, Iterable, Mapping, Sequence

from automation_studio.project_module_authoring import (
    ProjectModuleDefinition,
    effective_project_modules,
)

PROJECT_SPATIAL_LAYOUT_SCHEMA = "automation_studio_project_spatial_layout_v1"
PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION = 1
PROJECT_SPATIAL_LAYOUT_CONTRACT = (
    "saved_project_owned_complete_stable_module_spatial_layout_editing_metadata_v0_1"
)
PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION = (
    "orchestrator_true_center_role_sectors_complete_snapshot_v0_2"
)
PROJECT_SPATIAL_LAYOUT_TOP_LEVEL_KEYS: tuple[str, ...] = (
    "project_spatial_layout_schema",
    "project_spatial_layout_schema_version",
    "project_spatial_layout",
)

_MAX_ABS_COORDINATE = 1_000_000.0

_MODULE_KIND_LAYOUT: Mapping[str, tuple[float, float, str, int]] = {
    "orchestrator": (-145.0, -95.0, "center", 0),
    "observers": (-120.0, -390.0, "perception", 10),
    "movement": (-520.0, -210.0, "execution", 20),
    "combat": (-520.0, 80.0, "execution", 30),
    "items": (-330.0, 360.0, "execution", 40),
    "menu": (90.0, 360.0, "execution", 50),
    "recovery": (280.0, 80.0, "recovery", 60),
    "control_config": (280.0, -210.0, "resource", 70),
    "model_resources": (200.0, -390.0, "resource", 80),
    "run_records": (-120.0, 560.0, "result", 90),
}
_DUPLICATE_OFFSETS: tuple[tuple[float, float], ...] = (
    (150.0, 95.0),
    (-150.0, 95.0),
    (150.0, -95.0),
    (-150.0, -95.0),
)


@dataclass(frozen=True, slots=True)
class ProjectModuleSpatialPosition:
    module_id: str
    x: float
    y: float

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ProjectModuleSpatialPosition":
        data = dict(payload or {})
        return cls(
            module_id=str(data.get("module_id", "") or "").strip(),
            x=float(data.get("x", 0.0) or 0.0),
            y=float(data.get("y", 0.0) or 0.0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "module_id": self.module_id,
            "x": float(self.x),
            "y": float(self.y),
        }


@dataclass(frozen=True, slots=True)
class ProjectSpatialLayout:
    layout_algorithm_version: str
    module_positions: tuple[ProjectModuleSpatialPosition, ...]

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "ProjectSpatialLayout":
        data = dict(payload or {})
        rows = tuple(
            ProjectModuleSpatialPosition.from_dict(item)
            for item in tuple(data.get("module_positions", ()) or ())
        )
        return cls(
            layout_algorithm_version=str(
                data.get("layout_algorithm_version", PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION)
                or PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION
            ).strip(),
            module_positions=tuple(sorted(rows, key=lambda item: item.module_id)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "layout_algorithm_version": self.layout_algorithm_version,
            "module_positions": [
                item.to_dict()
                for item in sorted(self.module_positions, key=lambda row: row.module_id)
            ],
        }

    def position_map(self) -> dict[str, ProjectModuleSpatialPosition]:
        return {item.module_id: item for item in self.module_positions}


@dataclass(frozen=True, slots=True)
class ProjectSpatialLayoutValidationIssue:
    code: str
    message: str
    module_id: str = ""


class ProjectSpatialLayoutValidationError(ValueError):
    def __init__(self, issues: Sequence[ProjectSpatialLayoutValidationIssue]) -> None:
        self.issues = tuple(issues)
        detail = "; ".join(f"{item.code}: {item.message}" for item in self.issues)
        super().__init__(detail or "invalid project spatial layout")


def has_explicit_project_spatial_layout(project: Any) -> bool:
    layout = getattr(project, "project_spatial_layout", None)
    if layout is not None:
        return True
    return (
        str(getattr(project, "project_spatial_layout_schema", "") or "")
        == PROJECT_SPATIAL_LAYOUT_SCHEMA
        and int(getattr(project, "project_spatial_layout_schema_version", 0) or 0)
        == PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION
    )


def validate_project_spatial_layout(
    layout: ProjectSpatialLayout,
    *,
    expected_module_ids: Iterable[str] | None = None,
) -> tuple[ProjectSpatialLayoutValidationIssue, ...]:
    issues: list[ProjectSpatialLayoutValidationIssue] = []
    if not str(layout.layout_algorithm_version or "").strip():
        issues.append(
            ProjectSpatialLayoutValidationIssue(
                "PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION_INVALID",
                "layout_algorithm_version must be non-empty",
            )
        )
    seen: set[str] = set()
    for position in tuple(layout.module_positions):
        module_id = str(position.module_id or "").strip()
        if not module_id:
            issues.append(
                ProjectSpatialLayoutValidationIssue(
                    "PROJECT_SPATIAL_LAYOUT_MODULE_ID_INVALID",
                    "module_id must be non-empty",
                )
            )
        if module_id in seen:
            issues.append(
                ProjectSpatialLayoutValidationIssue(
                    "PROJECT_SPATIAL_LAYOUT_MODULE_ID_DUPLICATE",
                    "each module_id must have exactly one spatial position",
                    module_id,
                )
            )
        seen.add(module_id)
        for axis, value in (("x", position.x), ("y", position.y)):
            if not math.isfinite(float(value)) or abs(float(value)) > _MAX_ABS_COORDINATE:
                issues.append(
                    ProjectSpatialLayoutValidationIssue(
                        "PROJECT_SPATIAL_LAYOUT_COORDINATE_INVALID",
                        f"{axis} must be finite and within +/-{_MAX_ABS_COORDINATE:g}",
                        module_id,
                    )
                )
    if expected_module_ids is not None:
        expected = {str(item) for item in expected_module_ids}
        actual = set(seen)
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        for module_id in missing:
            issues.append(
                ProjectSpatialLayoutValidationIssue(
                    "PROJECT_SPATIAL_LAYOUT_ENTRY_MISSING",
                    "explicit layout must contain every current module_id",
                    module_id,
                )
            )
        for module_id in extra:
            issues.append(
                ProjectSpatialLayoutValidationIssue(
                    "PROJECT_SPATIAL_LAYOUT_ENTRY_ORPHANED",
                    "layout entry references a module_id that does not exist",
                    module_id,
                )
            )
    return tuple(issues)


def require_valid_project_spatial_layout(
    layout: ProjectSpatialLayout,
    *,
    expected_module_ids: Iterable[str] | None = None,
) -> ProjectSpatialLayout:
    issues = validate_project_spatial_layout(
        layout,
        expected_module_ids=expected_module_ids,
    )
    if issues:
        raise ProjectSpatialLayoutValidationError(issues)
    return layout


def parse_project_spatial_layout(payload: Mapping[str, Any] | None) -> ProjectSpatialLayout:
    return require_valid_project_spatial_layout(ProjectSpatialLayout.from_dict(payload))


def _base_layout_for_kind(module_kind: str, fallback_index: int) -> tuple[float, float, str, int]:
    return _MODULE_KIND_LAYOUT.get(
        str(module_kind or ""),
        (0.0, 700.0 + 160.0 * max(0, int(fallback_index)), "other", 999),
    )


def _candidate_for_occurrence(
    module_kind: str,
    occurrence_index: int,
    *,
    fallback_index: int,
) -> tuple[float, float]:
    anchor_x, anchor_y, _, _ = _base_layout_for_kind(module_kind, fallback_index)
    if occurrence_index <= 0:
        return anchor_x, anchor_y
    ring, slot = divmod(occurrence_index - 1, len(_DUPLICATE_OFFSETS))
    dx, dy = _DUPLICATE_OFFSETS[slot]
    scale = float(ring + 1)
    return anchor_x + dx * scale, anchor_y + dy * scale


def deterministic_default_project_spatial_layout(
    definitions: Iterable[ProjectModuleDefinition],
) -> ProjectSpatialLayout:
    rows = tuple(definitions)
    ordered = sorted(
        rows,
        key=lambda item: (
            _base_layout_for_kind(item.module_kind, 0)[3],
            item.module_id,
        ),
    )
    occurrences: dict[str, int] = {}
    positions: list[ProjectModuleSpatialPosition] = []
    for fallback_index, definition in enumerate(ordered):
        kind = str(definition.module_kind or "")
        occurrence = occurrences.get(kind, 0)
        occurrences[kind] = occurrence + 1
        x, y = _candidate_for_occurrence(
            kind,
            occurrence,
            fallback_index=fallback_index,
        )
        positions.append(
            ProjectModuleSpatialPosition(
                module_id=definition.module_id,
                x=x,
                y=y,
            )
        )
    return require_valid_project_spatial_layout(
        ProjectSpatialLayout(
            layout_algorithm_version=PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION,
            module_positions=tuple(sorted(positions, key=lambda item: item.module_id)),
        ),
        expected_module_ids=(item.module_id for item in rows),
    )


def effective_project_spatial_layout(project: Any) -> ProjectSpatialLayout:
    definitions = effective_project_modules(project)
    expected_ids = tuple(item.module_id for item in definitions)
    if has_explicit_project_spatial_layout(project):
        layout = getattr(project, "project_spatial_layout", None)
        if layout is None:
            layout = ProjectSpatialLayout(
                layout_algorithm_version=PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION,
                module_positions=(),
            )
        return require_valid_project_spatial_layout(layout, expected_module_ids=expected_ids)
    return deterministic_default_project_spatial_layout(definitions)


def materialized_project_spatial_layout_snapshot(project: Any) -> ProjectSpatialLayout:
    """Return a complete immutable snapshot without mutating the project."""

    return effective_project_spatial_layout(project)


def commit_project_spatial_layout(project: Any, layout: ProjectSpatialLayout) -> ProjectSpatialLayout:
    expected_ids = tuple(item.module_id for item in effective_project_modules(project))
    validated = require_valid_project_spatial_layout(
        layout,
        expected_module_ids=expected_ids,
    )
    project.project_spatial_layout_schema = PROJECT_SPATIAL_LAYOUT_SCHEMA
    project.project_spatial_layout_schema_version = PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION
    project.project_spatial_layout = validated
    return validated


def allocate_project_module_position(
    layout: ProjectSpatialLayout,
    definition: ProjectModuleDefinition,
) -> ProjectModuleSpatialPosition:
    occupied = {(round(item.x, 6), round(item.y, 6)) for item in layout.module_positions}
    fallback_index = len(layout.module_positions)
    for occurrence in range(0, 10_000):
        x, y = _candidate_for_occurrence(
            definition.module_kind,
            occurrence,
            fallback_index=fallback_index,
        )
        if (round(x, 6), round(y, 6)) not in occupied:
            return ProjectModuleSpatialPosition(definition.module_id, x, y)
    raise RuntimeError("unable to allocate a unique project module spatial position")


def layout_with_created_module(
    layout: ProjectSpatialLayout,
    definition: ProjectModuleDefinition,
) -> ProjectSpatialLayout:
    if definition.module_id in layout.position_map():
        raise ProjectSpatialLayoutValidationError(
            (
                ProjectSpatialLayoutValidationIssue(
                    "PROJECT_SPATIAL_LAYOUT_MODULE_ID_DUPLICATE",
                    "new module already has a layout entry",
                    definition.module_id,
                ),
            )
        )
    created = allocate_project_module_position(layout, definition)
    return ProjectSpatialLayout(
        layout_algorithm_version=layout.layout_algorithm_version,
        module_positions=tuple(
            sorted((*layout.module_positions, created), key=lambda item: item.module_id)
        ),
    )


def layout_without_module(layout: ProjectSpatialLayout, module_id: str) -> ProjectSpatialLayout:
    target = str(module_id or "").strip()
    return ProjectSpatialLayout(
        layout_algorithm_version=layout.layout_algorithm_version,
        module_positions=tuple(
            item for item in layout.module_positions if item.module_id != target
        ),
    )


def layout_with_module_position(
    layout: ProjectSpatialLayout,
    module_id: str,
    *,
    x: float,
    y: float,
) -> ProjectSpatialLayout:
    target = str(module_id or "").strip()
    found = False
    rows: list[ProjectModuleSpatialPosition] = []
    for item in layout.module_positions:
        if item.module_id == target:
            rows.append(replace(item, x=float(x), y=float(y)))
            found = True
        else:
            rows.append(item)
    if not found:
        raise KeyError(f"unknown project module_id: {target}")
    return ProjectSpatialLayout(
        layout_algorithm_version=layout.layout_algorithm_version,
        module_positions=tuple(sorted(rows, key=lambda item: item.module_id)),
    )


def validate_project_spatial_layout_bindings(project: Any) -> tuple[str, ...]:
    if not has_explicit_project_spatial_layout(project):
        return ()
    errors: list[str] = []
    if str(getattr(project, "project_spatial_layout_schema", "") or "") != PROJECT_SPATIAL_LAYOUT_SCHEMA:
        errors.append(
            "PROJECT_SPATIAL_LAYOUT_SCHEMA_UNSUPPORTED: "
            f"{getattr(project, 'project_spatial_layout_schema', '')!r}"
        )
    if int(getattr(project, "project_spatial_layout_schema_version", 0) or 0) != PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION:
        errors.append(
            "PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION_UNSUPPORTED: "
            f"{getattr(project, 'project_spatial_layout_schema_version', 0)!r}"
        )
    layout = getattr(project, "project_spatial_layout", None)
    if layout is None:
        errors.append("PROJECT_SPATIAL_LAYOUT_MISSING: explicit schema requires project_spatial_layout")
        return tuple(errors)
    expected_ids = tuple(item.module_id for item in effective_project_modules(project))
    for issue in validate_project_spatial_layout(layout, expected_module_ids=expected_ids):
        errors.append(f"{issue.code}: {issue.module_id}: {issue.message}")
    return tuple(errors)


def strip_project_spatial_layout_metadata(payload: Mapping[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    for key in PROJECT_SPATIAL_LAYOUT_TOP_LEVEL_KEYS:
        normalized.pop(key, None)
    return normalized


class ProjectSpatialLayoutAuthoringService:
    """Pure editing-domain layout service over one BlueprintV2Project."""

    def __init__(self, project: Any) -> None:
        self.project = project

    def snapshot(self) -> ProjectSpatialLayout:
        return effective_project_spatial_layout(self.project)

    def set_module_position(self, module_id: str, *, x: float, y: float) -> ProjectSpatialLayout:
        layout = materialized_project_spatial_layout_snapshot(self.project)
        candidate = layout_with_module_position(layout, module_id, x=x, y=y)
        return commit_project_spatial_layout(self.project, candidate)

    def reset_to_default(self) -> ProjectSpatialLayout:
        candidate = deterministic_default_project_spatial_layout(
            effective_project_modules(self.project)
        )
        return commit_project_spatial_layout(self.project, candidate)


class SpatialProjectLayoutStore:
    """Stateless read-only projection of one project document's layout metadata.

    The store keeps no coordinates, slots, revision, cache or persistence state.
    BlueprintV2Project remains the only saved editing fact.
    """

    def snapshot(self, project: Any) -> ProjectSpatialLayout:
        return effective_project_spatial_layout(project)


__all__ = [
    "PROJECT_SPATIAL_LAYOUT_SCHEMA",
    "PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION",
    "PROJECT_SPATIAL_LAYOUT_CONTRACT",
    "PROJECT_SPATIAL_LAYOUT_ALGORITHM_VERSION",
    "PROJECT_SPATIAL_LAYOUT_TOP_LEVEL_KEYS",
    "ProjectModuleSpatialPosition",
    "ProjectSpatialLayout",
    "ProjectSpatialLayoutValidationIssue",
    "ProjectSpatialLayoutValidationError",
    "has_explicit_project_spatial_layout",
    "validate_project_spatial_layout",
    "require_valid_project_spatial_layout",
    "parse_project_spatial_layout",
    "deterministic_default_project_spatial_layout",
    "effective_project_spatial_layout",
    "materialized_project_spatial_layout_snapshot",
    "commit_project_spatial_layout",
    "allocate_project_module_position",
    "layout_with_created_module",
    "layout_without_module",
    "layout_with_module_position",
    "validate_project_spatial_layout_bindings",
    "strip_project_spatial_layout_metadata",
    "ProjectSpatialLayoutAuthoringService",
    "SpatialProjectLayoutStore",
]
