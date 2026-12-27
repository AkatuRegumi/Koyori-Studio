from __future__ import annotations

from dataclasses import dataclass

from .project_navigation import (
    ModuleEntryViewModel,
    ModuleLocalAvailability,
    ModulePortSummary,
    ModuleReferenceSummary,
)
from .spatial_runtime_overlay import (
    SpatialRuntimeChannel,
    SpatialRuntimeEntityProjection,
    SpatialRuntimeOverlaySnapshot,
    SpatialRuntimePathProjection,
)

MODULE_LOCAL_ECOLOGY_SCHEMA = "module_local_ecology_v0_1"
MODULE_LOCAL_ECOLOGY_CONTRACT = (
    "readonly_formal_module_io_reference_result_and_selected_run_local_runtime_v0_1"
)


@dataclass(frozen=True, slots=True)
class ModuleLocalTraceHighlight:
    sequence: int
    label: str
    source_kind: str
    source_identity: str
    channel: str
    state: str


@dataclass(frozen=True, slots=True)
class ModuleLocalEvidenceSummary:
    source_identity: str
    label: str
    state: str
    detail: str


@dataclass(frozen=True, slots=True)
class ModuleLocalEcologyProjection:
    schema: str
    contract: str
    project_id: str
    module_id: str
    module_kind: str
    module_label: str
    editor_target: str
    editor_label: str
    run_id: str
    result_label: str
    result_detail: str
    input_ports: tuple[ModulePortSummary, ...]
    output_ports: tuple[ModulePortSummary, ...]
    references: tuple[ModuleReferenceSummary, ...]
    runtime_entities: tuple[SpatialRuntimeEntityProjection, ...]
    runtime_paths: tuple[SpatialRuntimePathProjection, ...]
    trace_highlights: tuple[ModuleLocalTraceHighlight, ...]
    evidence: tuple[ModuleLocalEvidenceSummary, ...]
    diagnostic_codes: tuple[str, ...]
    port_availability: ModuleLocalAvailability
    reference_availability: ModuleLocalAvailability
    readonly: bool = True
    serialized: bool = False
    blueprint_node: bool = False

    @property
    def accepted(self) -> bool:
        return bool(self.project_id and self.module_id and self.readonly)

    @property
    def runtime_available(self) -> bool:
        return bool(self.runtime_entities or self.runtime_paths)


def build_module_local_ecology_projection(
    module: ModuleEntryViewModel,
    overlay: SpatialRuntimeOverlaySnapshot | None = None,
    *,
    max_runtime_entities: int = 8,
    max_runtime_paths: int = 8,
    max_trace_highlights: int = 8,
    max_evidence: int = 4,
) -> ModuleLocalEcologyProjection:
    """Project one L3 local ecology without manufacturing module associations.

    Editing facts come from the saved Blueprint/project projection carried by the
    ModuleEntryViewModel. Runtime facts come from exactly one accepted overlay/run.
    Missing facts remain explicit diagnostics.
    """

    facts = module.local_editing_facts
    diagnostics = list(facts.diagnostic_codes if facts is not None else ())
    input_ports = tuple(facts.input_ports if facts is not None else ())
    output_ports = tuple(facts.output_ports if facts is not None else ())
    references = tuple(facts.references if facts is not None else ())
    port_availability = (
        facts.port_availability
        if facts is not None
        else ModuleLocalAvailability.NOT_AVAILABLE
    )
    reference_availability = (
        facts.reference_availability
        if facts is not None
        else ModuleLocalAvailability.NOT_AVAILABLE
    )

    project_id = str(module.identity.project_id)
    module_id = str(module.identity.module_id)
    module_visual_id = f"spatial:module:{module_id}"
    accepted_overlay = bool(
        overlay is not None
        and overlay.accepted
        and overlay.project_id == project_id
        and overlay.run_id
    )
    runtime_entities: tuple[SpatialRuntimeEntityProjection, ...] = ()
    runtime_paths: tuple[SpatialRuntimePathProjection, ...] = ()
    trace_highlights: tuple[ModuleLocalTraceHighlight, ...] = ()
    evidence: tuple[ModuleLocalEvidenceSummary, ...] = ()
    run_id = ""
    if accepted_overlay and overlay is not None:
        run_id = overlay.run_id
        direct = [item for item in overlay.entities if item.module_id == module_id]
        connected_paths = [
            item
            for item in overlay.paths
            if module_visual_id in {
                item.source_visual_entity_id,
                item.target_visual_entity_id,
            }
        ]
        connected_visual_ids = {
            visual_id
            for item in connected_paths
            for visual_id in (
                item.source_visual_entity_id,
                item.target_visual_entity_id,
            )
            if visual_id != module_visual_id
        }
        connected = [
            item
            for item in overlay.runtime_micro_entities
            if item.visual_entity_id in connected_visual_ids
        ]
        runtime_entities = tuple((direct + connected)[: max(0, max_runtime_entities)])
        runtime_paths = tuple(
            sorted(
                connected_paths,
                key=lambda item: (-int(item.source_sequence), item.path_id),
            )[: max(0, max_runtime_paths)]
        )
        trace_highlights = tuple(
            ModuleLocalTraceHighlight(
                sequence=max(0, int(item.source_sequence)),
                label=item.label,
                source_kind=item.source_kind,
                source_identity=item.source_identity,
                channel=item.channel.value,
                state=item.state.value,
            )
            for item in runtime_paths[: max(0, max_trace_highlights)]
        )
        evidence_rows: list[ModuleLocalEvidenceSummary] = []
        for item in runtime_entities:
            if item.channel is SpatialRuntimeChannel.EVIDENCE:
                evidence_rows.append(
                    ModuleLocalEvidenceSummary(
                        source_identity=item.source_identity,
                        label=item.label,
                        state=item.state.value,
                        detail=item.detail,
                    )
                )
        for item in runtime_paths:
            if item.channel is SpatialRuntimeChannel.EVIDENCE:
                evidence_rows.append(
                    ModuleLocalEvidenceSummary(
                        source_identity=item.source_identity,
                        label=item.label,
                        state=item.state.value,
                        detail=item.detail,
                    )
                )
        dedup: dict[str, ModuleLocalEvidenceSummary] = {}
        for item in evidence_rows:
            dedup.setdefault(item.source_identity, item)
        evidence = tuple(tuple(dedup.values())[: max(0, max_evidence)])
        if not direct and not connected_paths:
            diagnostics.append("LOCAL_TOPOLOGY_UNMAPPED")
        if not evidence:
            diagnostics.append("RELATED_EVIDENCE_NOT_AVAILABLE")
    else:
        diagnostics.append("RUNTIME_FACT_NOT_AVAILABLE")

    badge = module.status_badge
    return ModuleLocalEcologyProjection(
        schema=MODULE_LOCAL_ECOLOGY_SCHEMA,
        contract=MODULE_LOCAL_ECOLOGY_CONTRACT,
        project_id=project_id,
        module_id=module_id,
        module_kind=str(module.identity.module_kind),
        module_label=module.label,
        editor_target=module.editor_target,
        editor_label=module.editor_label,
        run_id=run_id,
        result_label=str(badge.label or badge.status),
        result_detail=str(badge.detail or ""),
        input_ports=input_ports,
        output_ports=output_ports,
        references=references,
        runtime_entities=runtime_entities,
        runtime_paths=runtime_paths,
        trace_highlights=trace_highlights,
        evidence=evidence,
        diagnostic_codes=tuple(dict.fromkeys(diagnostics)),
        port_availability=port_availability,
        reference_availability=reference_availability,
    )
