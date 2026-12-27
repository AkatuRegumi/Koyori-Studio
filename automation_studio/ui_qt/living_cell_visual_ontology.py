from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping

from automation_studio.project_module_authoring import (
    EDITOR_TARGET_BLUEPRINT,
    EDITOR_TARGET_PROJECT_DIAGNOSTICS,
    EDITOR_TARGET_RESOURCES,
    EDITOR_TARGET_RUNTIME_DEBUG,
    EDITOR_TARGET_WATCHERS,
    MODULE_KIND_COMBAT,
    MODULE_KIND_CONTROL_CONFIG,
    MODULE_KIND_ITEMS,
    MODULE_KIND_MENU,
    MODULE_KIND_MODEL_RESOURCES,
    MODULE_KIND_MOVEMENT,
    MODULE_KIND_OBSERVERS,
    MODULE_KIND_ORCHESTRATOR,
    MODULE_KIND_RECOVERY,
    MODULE_KIND_RUN_RECORDS,
)

LIVING_CELL_VISUAL_ONTOLOGY_SCHEMA = "living_cell_visual_ontology_v0_1"
LIVING_CELL_VISUAL_ONTOLOGY_CONTRACT = (
    "editing_identity_derived_structural_roles_and_semantic_tokens_v0_1"
)


class StructuralVisualRole(str, Enum):
    """Editing-domain presentation roles for the living-cell Scene.

    These values are visual ontology only.  They never enter Blueprint v2,
    RuntimePlan, Controller selection, resource permission or input semantics.
    """

    PROJECT_CELL = "PROJECT_CELL"
    PROJECT_MEMBRANE = "PROJECT_MEMBRANE"
    ORCHESTRATOR_NUCLEUS = "ORCHESTRATOR_NUCLEUS"
    PERCEPTION_ORGANELLE = "PERCEPTION_ORGANELLE"
    EXECUTION_ORGANELLE = "EXECUTION_ORGANELLE"
    RESOURCE_ORGANELLE = "RESOURCE_ORGANELLE"
    RESULT_ORGANELLE = "RESULT_ORGANELLE"
    RECOVERY_ORGANELLE = "RECOVERY_ORGANELLE"


class LivingCellShapeFamily(str, Enum):
    PROJECT_MEMBRANE = "project_membrane"
    NUCLEUS = "nucleus"
    SENSOR_VESICLE = "sensor_vesicle"
    CONTRACTILE_CAPSULE = "contractile_capsule"
    RESOURCE_STACK = "resource_stack"
    RESULT_VESICLE = "result_vesicle"
    RECOVERY_SHELL = "recovery_shell"


@dataclass(frozen=True, slots=True)
class LivingCellSemanticToken:
    role: StructuralVisualRole
    shape_family: LivingCellShapeFamily
    accent_hex: str
    secondary_hex: str
    halo_hex: str
    fill_mix: float
    inner_fill_mix: float
    outline_width: float
    inner_ring_count: int
    glyph: str

    def __post_init__(self) -> None:
        for value in (self.accent_hex, self.secondary_hex, self.halo_hex):
            if len(value) != 7 or not value.startswith("#"):
                raise ValueError(f"invalid semantic token colour: {value}")
        if not 0.0 <= self.fill_mix <= 1.0:
            raise ValueError("fill_mix must be within 0..1")
        if not 0.0 <= self.inner_fill_mix <= 1.0:
            raise ValueError("inner_fill_mix must be within 0..1")
        if self.outline_width <= 0.0:
            raise ValueError("outline_width must be positive")
        if self.inner_ring_count < 0:
            raise ValueError("inner_ring_count cannot be negative")


_TOKENS: Mapping[StructuralVisualRole, LivingCellSemanticToken] = MappingProxyType(
    {
        StructuralVisualRole.PROJECT_CELL: LivingCellSemanticToken(
            role=StructuralVisualRole.PROJECT_CELL,
            shape_family=LivingCellShapeFamily.PROJECT_MEMBRANE,
            accent_hex="#55D8C7",
            secondary_hex="#5B8DEF",
            halo_hex="#82F0E3",
            fill_mix=0.11,
            inner_fill_mix=0.06,
            outline_width=2.2,
            inner_ring_count=2,
            glyph="project",
        ),
        StructuralVisualRole.PROJECT_MEMBRANE: LivingCellSemanticToken(
            role=StructuralVisualRole.PROJECT_MEMBRANE,
            shape_family=LivingCellShapeFamily.PROJECT_MEMBRANE,
            accent_hex="#67E1D0",
            secondary_hex="#648BFF",
            halo_hex="#A0FFF3",
            fill_mix=0.09,
            inner_fill_mix=0.04,
            outline_width=2.8,
            inner_ring_count=2,
            glyph="membrane",
        ),
        StructuralVisualRole.ORCHESTRATOR_NUCLEUS: LivingCellSemanticToken(
            role=StructuralVisualRole.ORCHESTRATOR_NUCLEUS,
            shape_family=LivingCellShapeFamily.NUCLEUS,
            accent_hex="#A78BFA",
            secondary_hex="#60A5FA",
            halo_hex="#D8CBFF",
            fill_mix=0.19,
            inner_fill_mix=0.10,
            outline_width=2.7,
            inner_ring_count=3,
            glyph="nucleus",
        ),
        StructuralVisualRole.PERCEPTION_ORGANELLE: LivingCellSemanticToken(
            role=StructuralVisualRole.PERCEPTION_ORGANELLE,
            shape_family=LivingCellShapeFamily.SENSOR_VESICLE,
            accent_hex="#38BDF8",
            secondary_hex="#22D3EE",
            halo_hex="#9DEBFF",
            fill_mix=0.15,
            inner_fill_mix=0.08,
            outline_width=2.1,
            inner_ring_count=2,
            glyph="sensor",
        ),
        StructuralVisualRole.EXECUTION_ORGANELLE: LivingCellSemanticToken(
            role=StructuralVisualRole.EXECUTION_ORGANELLE,
            shape_family=LivingCellShapeFamily.CONTRACTILE_CAPSULE,
            accent_hex="#34D399",
            secondary_hex="#2DD4BF",
            halo_hex="#A7F3D0",
            fill_mix=0.14,
            inner_fill_mix=0.07,
            outline_width=2.1,
            inner_ring_count=1,
            glyph="execute",
        ),
        StructuralVisualRole.RESOURCE_ORGANELLE: LivingCellSemanticToken(
            role=StructuralVisualRole.RESOURCE_ORGANELLE,
            shape_family=LivingCellShapeFamily.RESOURCE_STACK,
            accent_hex="#F59E0B",
            secondary_hex="#FBBF24",
            halo_hex="#FDE68A",
            fill_mix=0.14,
            inner_fill_mix=0.07,
            outline_width=2.1,
            inner_ring_count=2,
            glyph="resource",
        ),
        StructuralVisualRole.RESULT_ORGANELLE: LivingCellSemanticToken(
            role=StructuralVisualRole.RESULT_ORGANELLE,
            shape_family=LivingCellShapeFamily.RESULT_VESICLE,
            accent_hex="#F472B6",
            secondary_hex="#C084FC",
            halo_hex="#FBCFE8",
            fill_mix=0.14,
            inner_fill_mix=0.07,
            outline_width=2.1,
            inner_ring_count=2,
            glyph="result",
        ),
        StructuralVisualRole.RECOVERY_ORGANELLE: LivingCellSemanticToken(
            role=StructuralVisualRole.RECOVERY_ORGANELLE,
            shape_family=LivingCellShapeFamily.RECOVERY_SHELL,
            accent_hex="#FB7185",
            secondary_hex="#F97316",
            halo_hex="#FECDD3",
            fill_mix=0.15,
            inner_fill_mix=0.08,
            outline_width=2.3,
            inner_ring_count=2,
            glyph="recovery",
        ),
    }
)

LIVING_CELL_SEMANTIC_TOKENS: Mapping[
    StructuralVisualRole, LivingCellSemanticToken
] = _TOKENS


def semantic_token_for_role(role: StructuralVisualRole) -> LivingCellSemanticToken:
    return LIVING_CELL_SEMANTIC_TOKENS[StructuralVisualRole(role)]


def structural_visual_role_for_module(
    module_kind: str,
    editor_target: str,
) -> StructuralVisualRole:
    """Derive one visual role from existing formal editing facts.

    The module kind is authoritative.  The editor target provides a deterministic
    forward-compatible fallback for future valid module kinds.  No visual field is
    persisted back into project data and users cannot use colour/shape to change
    module behaviour.
    """

    kind = str(module_kind or "").strip()
    target = str(editor_target or "").strip()

    if kind == MODULE_KIND_ORCHESTRATOR:
        return StructuralVisualRole.ORCHESTRATOR_NUCLEUS
    if kind == MODULE_KIND_OBSERVERS:
        return StructuralVisualRole.PERCEPTION_ORGANELLE
    if kind == MODULE_KIND_RECOVERY:
        return StructuralVisualRole.RECOVERY_ORGANELLE
    if kind in {MODULE_KIND_CONTROL_CONFIG, MODULE_KIND_MODEL_RESOURCES}:
        return StructuralVisualRole.RESOURCE_ORGANELLE
    if kind == MODULE_KIND_RUN_RECORDS:
        return StructuralVisualRole.RESULT_ORGANELLE
    if kind in {
        MODULE_KIND_MOVEMENT,
        MODULE_KIND_COMBAT,
        MODULE_KIND_ITEMS,
        MODULE_KIND_MENU,
    }:
        return StructuralVisualRole.EXECUTION_ORGANELLE

    if target == EDITOR_TARGET_WATCHERS:
        return StructuralVisualRole.PERCEPTION_ORGANELLE
    if target == EDITOR_TARGET_RESOURCES:
        return StructuralVisualRole.RESOURCE_ORGANELLE
    if target in {EDITOR_TARGET_RUNTIME_DEBUG, EDITOR_TARGET_PROJECT_DIAGNOSTICS}:
        return StructuralVisualRole.RESULT_ORGANELLE
    if target == EDITOR_TARGET_BLUEPRINT:
        return StructuralVisualRole.EXECUTION_ORGANELLE
    raise ValueError(
        f"cannot derive structural visual role from module_kind={kind!r}, "
        f"editor_target={target!r}"
    )


__all__ = [
    "LIVING_CELL_VISUAL_ONTOLOGY_SCHEMA",
    "LIVING_CELL_VISUAL_ONTOLOGY_CONTRACT",
    "StructuralVisualRole",
    "LivingCellShapeFamily",
    "LivingCellSemanticToken",
    "LIVING_CELL_SEMANTIC_TOKENS",
    "semantic_token_for_role",
    "structural_visual_role_for_module",
]
