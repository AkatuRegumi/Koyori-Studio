from __future__ import annotations

from dataclasses import replace
from math import hypot
from typing import Mapping

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QRadialGradient,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsObject,
    QGraphicsScene,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QWidget,
)

from ..failure_evidence_drilldown import FailureEvidenceDrilldownSnapshot
from ..fact_driven_motion import (
    FactDrivenMotionKind,
    motion_allowed,
    motion_projection_for_visual_state,
)
from ..scene_first_diagnostics import DiagnosticStatus, SceneDiagnosticPath
from ..canvas.viewport_pan import grab_pan_scroll_targets
from ..canvas.viewport_zoom import anchored_zoom_center, clamped_zoom_target
from ..canvas.interaction_policy import (
    button_name as shared_button_name,
    is_pan_gesture as shared_is_pan_gesture,
    should_zoom_wheel,
    stable_wheel_delta,
)
from ..input_profile import CanvasInputProfile, get_preset
from ..spatial_display_preferences import SpatialDisplayPreferences
from ..spatial_scale_policy import (
    SpatialCandidate,
    SpatialMaterializationPlan,
    build_spatial_materialization_plan,
)
from ..same_space_mode import (
    SameSpaceModeProjection,
    resolve_same_space_mode_projection,
)
from ..workspace_lifecycle import WorkspaceMode
from ..living_cell_visual_ontology import (
    LivingCellShapeFamily,
    StructuralVisualRole,
    semantic_token_for_role,
)
from ..project_navigation import (
    ModuleKind,
    NavigationLevel,
    NavigationState,
    ProjectSpaceViewModel,
    ReadonlyStatusBadge,
)
from ..project_spatial_scene import (
    PROJECT_NODE_HEIGHT,
    PROJECT_NODE_WIDTH,
    MIN_SPATIAL_ZOOM,
    MAX_SPATIAL_ZOOM,
    SemanticZoomBand,
    SpatialInteractionSnapshot,
    SpatialInteractionStore,
    SpatialReferenceEndpointProjection,
    SpatialEditingRelationDiagnosticProjection,
    SpatialRelationKind,
    SpatialRelationProjectionState,
    ProjectInternalSceneProjection,
    ProjectInternalZoomBand,
    SpatialInternalViewportSnapshot,
    SpatialInternalViewportStore,
    SpatialModuleNodeProjection,
    SpatialModuleStatusOverlaySnapshot,
    SpatialProjectNodeProjection,
    SpatialSceneProjection,
    SpatialStatusOverlaySnapshot,
    SpatialViewportSnapshot,
    SpatialViewportStore,
    project_internal_scene_with_module_position,
    project_internal_zoom_band,
    spatial_scene_with_adaptive_project_organism,
    build_structural_visual_projection,
    build_unified_semantic_context_snapshot,
    derive_unified_module_owner_index,
    StructuralVisualProjection,
    unified_semantic_display_policy,
    unified_semantic_zoom_band,
    unified_hierarchical_scene_with_presentation_owner,
    UnifiedHierarchicalSceneProjection,
    PresentationFocusAcquisitionSource,
    PresentationFocusState,
    SpatialDiagnosticPresentation,
    SpatialObjectAdmissionDecision,
    SpatialPresentationRole,
    SpatialSceneObjectCategory,
    UnifiedSemanticContextSnapshot,
    UnifiedSemanticZoomBand,
    UNIFIED_L0_TO_L1_ENTER_ZOOM,
    UNIFIED_L1_TO_L0_EXIT_ZOOM,
    UNIFIED_L2_TO_L1_EXIT_ZOOM,
    UNIFIED_L3_TO_L2_EXIT_ZOOM,
    UNIFIED_L4_TO_L3_EXIT_ZOOM,
    UNIFIED_L2_TO_L3_ENTER_ZOOM,
)
from ..module_local_ecology import (
    ModuleLocalEcologyProjection,
    build_module_local_ecology_projection,
)
from ..l4_readonly_projection import (
    L4EdgeProjection,
    L4NodeProjection,
    L4ProjectionAvailability,
    L4ReadOnlyProjection,
)
from ..live_orchestrator_projection import (
    LiveOrchestratorProjection,
    OrchestratorFactKind,
)
from ..runtime_spatial_channels import (
    RuntimeSpatialChannelsSnapshot,
    RuntimeTopologyChannelProjection,
    RuntimeTraceEventProjection,
)
from ..task_flow_spatial_preview import (
    TaskFlowPreviewEdge,
    TaskFlowPreviewNode,
    TaskFlowPreviewNodeKind,
)
from ..spatial_projection_truth import RuntimeProjectionBindingKind
from ..spatial_runtime_overlay import (
    SpatialRuntimeChannel,
    SpatialRuntimeEntityProjection,
    SpatialRuntimeOverlaySnapshot,
    SpatialRuntimePathProjection,
    SpatialRuntimeState,
)
from ..spatial_visual_layering import (
    RuntimeFactLayer,
    RuntimeVisualState,
    SPATIAL_VISUAL_LAYER_Z,
    SpatialVisualLayer,
    editing_relation_visual_token,
    visual_layer_for_runtime_fact,
)
from ..spatial_navigation_aids import (
    SpatialRectProjection,
    SpatialViewportHistoryStore,
    SpatialViewportSurface,
    build_internal_minimap_snapshot,
    build_project_minimap_snapshot,
    build_unified_minimap_snapshot,
    expanded_spatial_scene_rect,
    viewport_history_record_from_snapshot,
    zoom_history_checkpoint_is_meaningful,
)
from .spatial_navigation_hud import SpatialNavigationHud



def _runtime_color(channel: SpatialRuntimeChannel, state: SpatialRuntimeState) -> QColor:
    if state is SpatialRuntimeState.FAILED:
        return QColor("#ff5b67")
    if state is SpatialRuntimeState.INVALID:
        return QColor("#ff6b7a")
    if state is SpatialRuntimeState.REFUSED:
        return QColor("#f1a94e")
    if state is SpatialRuntimeState.STALE:
        return QColor("#e8c04f")
    if state in {SpatialRuntimeState.CANCELLED, SpatialRuntimeState.PREEMPTED}:
        return QColor("#8792a3")
    if state in {SpatialRuntimeState.WAITING, SpatialRuntimeState.WAITING_FOR_INPUT}:
        return QColor("#7f91a8")
    if channel is SpatialRuntimeChannel.EVIDENCE:
        return QColor("#4aa3ff")
    if channel is SpatialRuntimeChannel.INTENT:
        return QColor("#43d7e8")
    if channel is SpatialRuntimeChannel.CONTROL:
        return QColor("#5bd68b")
    if channel is SpatialRuntimeChannel.RESULT:
        return QColor("#a78bfa")
    return QColor("#53c7d8")


def _runtime_state_label(entity: SpatialRuntimeEntityProjection | None) -> str:
    if entity is None:
        return ""
    return f"{entity.channel.value} · {entity.visual_state.value}"


def _mix_color(base: QColor, accent: QColor, ratio: float, *, alpha: int | None = None) -> QColor:
    weight = max(0.0, min(1.0, float(ratio)))
    mixed = QColor(
        round(base.red() * (1.0 - weight) + accent.red() * weight),
        round(base.green() * (1.0 - weight) + accent.green() * weight),
        round(base.blue() * (1.0 - weight) + accent.blue() * weight),
    )
    mixed.setAlpha(base.alpha() if alpha is None else max(0, min(255, int(alpha))))
    return mixed


def _cosmetic_pen(color: QColor, width: float, style=Qt.SolidLine) -> QPen:
    pen = QPen(color, float(width), style)
    pen.setCosmetic(True)
    return pen


class _FactMotionController:
    """Small presentation state reused by existing spatial items and timer."""

    def __init__(self) -> None:
        self._projection = motion_projection_for_visual_state(RuntimeVisualState.IDLE)
        self._enabled = True
        self._phase = 0.0
        self._remaining_steps = 0
        self._source_signature: tuple[object, ...] = ()

    @property
    def kind(self) -> FactDrivenMotionKind:
        return self._projection.kind

    @property
    def projection(self):
        return self._projection

    @property
    def phase(self) -> float:
        return self._phase

    @property
    def active(self) -> bool:
        return bool(
            self._enabled
            and (self._projection.continuous or self._remaining_steps > 0)
        )

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._phase = 0.0

    def set_runtime_entity(
        self, entity: SpatialRuntimeEntityProjection | None
    ) -> None:
        if entity is None:
            self._projection = motion_projection_for_visual_state(
                RuntimeVisualState.IDLE
            )
            self._source_signature = ()
            self._phase = 0.0
            self._remaining_steps = 0
            return
        projection = motion_projection_for_visual_state(entity.visual_state)
        signature = (
            entity.run_id,
            entity.source_kind,
            entity.source_identity,
            int(entity.source_revision),
            projection.visual_state.value,
        )
        changed = signature != self._source_signature
        self._projection = projection
        self._source_signature = signature
        if projection.continuous:
            self._remaining_steps = 0
        elif changed:
            self._remaining_steps = projection.pulse_steps
            self._phase = 0.0
        elif not projection.has_motion:
            self._remaining_steps = 0
            self._phase = 0.0

    def advance(self) -> bool:
        if not self.active:
            return False
        self._phase = (self._phase + 0.16) % 1.0
        if not self._projection.continuous and self._remaining_steps > 0:
            self._remaining_steps -= 1
        return True


def _draw_fact_motion_overlay(
    painter: QPainter,
    rect: QRectF,
    role: StructuralVisualRole,
    *,
    color: QColor,
    controller: _FactMotionController,
) -> None:
    """Draw bounded motion while preserving static fact encodings."""

    kind = controller.kind
    if kind is FactDrivenMotionKind.NONE:
        return
    phase = controller.phase
    base_path = _living_cell_role_path(rect.adjusted(7.0, 7.0, -7.0, -7.0), role)
    painter.setBrush(Qt.NoBrush)
    if kind is FactDrivenMotionKind.ACTIVE_FLOW and controller.active:
        glow = QColor(color)
        glow.setAlpha(95 + int(70 * (1.0 - abs(phase * 2.0 - 1.0))))
        painter.setPen(_cosmetic_pen(glow, 2.4))
        painter.drawPath(base_path)
        painter.setPen(Qt.NoPen)
        particle = QColor(color)
        particle.setAlpha(220)
        painter.setBrush(QBrush(particle))
        for offset in (0.0, 0.33, 0.66):
            point = base_path.pointAtPercent((phase + offset) % 1.0)
            painter.drawEllipse(point, 2.8, 2.8)
        return
    if kind in {
        FactDrivenMotionKind.COMPLETION_PULSE,
        FactDrivenMotionKind.FAULT_ORIGIN_PULSE,
    } and controller.active:
        expansion = 3.0 + 8.0 * phase
        pulse_rect = rect.adjusted(-expansion, -expansion, expansion, expansion)
        pulse = QColor(color)
        pulse.setAlpha(max(32, int(190 * (1.0 - phase))))
        painter.setPen(_cosmetic_pen(pulse, 2.2))
        painter.drawPath(_living_cell_role_path(pulse_rect, role))


def _project_membrane_path(rect: QRectF) -> QPainterPath:
    """Return one smooth, rounded and deterministic project membrane.

    The membrane keeps the living-cell metaphor without intentionally wobbly
    geometry.  It is presentation-only and never changes saved module positions
    or Runtime semantics.
    """

    r = rect.normalized()
    radius = min(r.width() * 0.22, r.height() * 0.30, 72.0)
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    return path


def _nucleus_path(rect: QRectF) -> QPainterPath:
    r = rect.normalized()
    path = QPainterPath()
    path.moveTo(r.center().x(), r.top())
    path.cubicTo(r.right() + r.width() * 0.02, r.top() + r.height() * 0.08,
                 r.right() - r.width() * 0.01, r.bottom() - r.height() * 0.10,
                 r.center().x(), r.bottom())
    path.cubicTo(r.left() - r.width() * 0.02, r.bottom() - r.height() * 0.08,
                 r.left() + r.width() * 0.01, r.top() + r.height() * 0.12,
                 r.center().x(), r.top())
    path.closeSubpath()
    return path


def _sensor_vesicle_path(rect: QRectF) -> QPainterPath:
    r = rect.normalized()
    path = QPainterPath()
    path.moveTo(r.left() + r.width() * 0.18, r.top() + r.height() * 0.08)
    path.cubicTo(r.left() + r.width() * 0.30, r.top() - r.height() * 0.05,
                 r.left() + r.width() * 0.44, r.top() + r.height() * 0.02,
                 r.center().x(), r.top() + r.height() * 0.10)
    path.cubicTo(r.left() + r.width() * 0.60, r.top() - r.height() * 0.03,
                 r.left() + r.width() * 0.78, r.top() - r.height() * 0.01,
                 r.right() - r.width() * 0.10, r.top() + r.height() * 0.17)
    path.cubicTo(r.right() + r.width() * 0.01, r.top() + r.height() * 0.38,
                 r.right() - r.width() * 0.02, r.bottom() - r.height() * 0.14,
                 r.right() - r.width() * 0.18, r.bottom() - r.height() * 0.06)
    path.cubicTo(r.left() + r.width() * 0.65, r.bottom() + r.height() * 0.02,
                 r.left() + r.width() * 0.29, r.bottom() + r.height() * 0.02,
                 r.left() + r.width() * 0.15, r.bottom() - r.height() * 0.07)
    path.cubicTo(r.left() - r.width() * 0.01, r.bottom() - r.height() * 0.25,
                 r.left() + r.width() * 0.01, r.top() + r.height() * 0.28,
                 r.left() + r.width() * 0.18, r.top() + r.height() * 0.08)
    path.closeSubpath()
    return path


def _contractile_capsule_path(rect: QRectF) -> QPainterPath:
    r = rect.normalized()
    inset = min(r.height() * 0.18, 22.0)
    path = QPainterPath()
    path.moveTo(r.left() + inset, r.top() + r.height() * 0.06)
    path.lineTo(r.right() - inset, r.top() + r.height() * 0.06)
    path.cubicTo(r.right(), r.top() + r.height() * 0.22,
                 r.right(), r.bottom() - r.height() * 0.22,
                 r.right() - inset, r.bottom() - r.height() * 0.06)
    path.lineTo(r.left() + inset, r.bottom() - r.height() * 0.06)
    path.cubicTo(r.left(), r.bottom() - r.height() * 0.22,
                 r.left(), r.top() + r.height() * 0.22,
                 r.left() + inset, r.top() + r.height() * 0.06)
    path.closeSubpath()
    return path


def _resource_stack_path(rect: QRectF) -> QPainterPath:
    r = rect.normalized()
    cut = min(r.width(), r.height()) * 0.16
    path = QPainterPath()
    path.moveTo(r.left() + cut, r.top())
    path.lineTo(r.right() - cut * 0.65, r.top())
    path.quadTo(r.right(), r.top(), r.right(), r.top() + cut)
    path.lineTo(r.right(), r.bottom() - cut)
    path.quadTo(r.right(), r.bottom(), r.right() - cut, r.bottom())
    path.lineTo(r.left() + cut * 0.65, r.bottom())
    path.quadTo(r.left(), r.bottom(), r.left(), r.bottom() - cut)
    path.lineTo(r.left(), r.top() + cut)
    path.quadTo(r.left(), r.top(), r.left() + cut, r.top())
    path.closeSubpath()
    return path


def _result_vesicle_path(rect: QRectF) -> QPainterPath:
    r = rect.normalized()
    path = QPainterPath()
    path.moveTo(r.center().x(), r.top())
    path.cubicTo(r.right() - r.width() * 0.04, r.top() + r.height() * 0.08,
                 r.right() + r.width() * 0.01, r.bottom() - r.height() * 0.30,
                 r.center().x(), r.bottom())
    path.cubicTo(r.left() - r.width() * 0.01, r.bottom() - r.height() * 0.30,
                 r.left() + r.width() * 0.04, r.top() + r.height() * 0.08,
                 r.center().x(), r.top())
    path.closeSubpath()
    return path


def _recovery_shell_path(rect: QRectF) -> QPainterPath:
    r = rect.normalized()
    path = QPainterPath()
    path.moveTo(r.center().x(), r.top())
    path.cubicTo(r.right() - r.width() * 0.06, r.top() + r.height() * 0.06,
                 r.right() + r.width() * 0.01, r.center().y(),
                 r.right() - r.width() * 0.12, r.bottom() - r.height() * 0.16)
    path.cubicTo(r.center().x() + r.width() * 0.18, r.bottom() + r.height() * 0.02,
                 r.center().x() - r.width() * 0.18, r.bottom() + r.height() * 0.02,
                 r.left() + r.width() * 0.12, r.bottom() - r.height() * 0.16)
    path.cubicTo(r.left() - r.width() * 0.01, r.center().y(),
                 r.left() + r.width() * 0.06, r.top() + r.height() * 0.06,
                 r.center().x(), r.top())
    path.closeSubpath()
    return path


def _living_cell_role_path(rect: QRectF, role: StructuralVisualRole) -> QPainterPath:
    token = semantic_token_for_role(role)
    family = token.shape_family
    if family is LivingCellShapeFamily.PROJECT_MEMBRANE:
        return _project_membrane_path(rect)
    if family is LivingCellShapeFamily.NUCLEUS:
        return _nucleus_path(rect)
    if family is LivingCellShapeFamily.SENSOR_VESICLE:
        return _sensor_vesicle_path(rect)
    if family is LivingCellShapeFamily.CONTRACTILE_CAPSULE:
        return _contractile_capsule_path(rect)
    if family is LivingCellShapeFamily.RESOURCE_STACK:
        return _resource_stack_path(rect)
    if family is LivingCellShapeFamily.RESULT_VESICLE:
        return _result_vesicle_path(rect)
    if family is LivingCellShapeFamily.RECOVERY_SHELL:
        return _recovery_shell_path(rect)
    raise ValueError(f"unsupported living-cell shape family: {family}")


def _draw_living_cell_surface(
    painter: QPainter,
    rect: QRectF,
    role: StructuralVisualRole,
    *,
    selected: bool,
    focused: bool,
) -> QPainterPath:
    palette = QApplication.palette()
    token = semantic_token_for_role(role)
    accent = QColor(token.accent_hex)
    secondary = QColor(token.secondary_hex)
    halo = QColor(token.halo_hex)
    path = _living_cell_role_path(rect, role)

    painter.setRenderHint(QPainter.Antialiasing, True)
    halo.setAlpha(48 if selected or focused else 24)
    painter.setPen(_cosmetic_pen(halo, 8.0 if selected or focused else 5.0))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(path)

    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, _mix_color(palette.base().color(), accent, token.fill_mix + 0.05))
    gradient.setColorAt(0.55, _mix_color(palette.base().color(), secondary, token.fill_mix))
    gradient.setColorAt(1.0, _mix_color(palette.alternateBase().color(), accent, token.inner_fill_mix))
    border = palette.highlight().color() if selected else accent
    painter.setPen(_cosmetic_pen(border, 3.2 if selected else token.outline_width))
    painter.setBrush(QBrush(gradient))
    painter.drawPath(path)

    for index in range(token.inner_ring_count):
        inset = 6.0 + index * 5.0
        inner_rect = rect.adjusted(inset, inset, -inset, -inset)
        if inner_rect.width() <= 8.0 or inner_rect.height() <= 8.0:
            break
        ring = _living_cell_role_path(inner_rect, role)
        ring_color = QColor(secondary if index % 2 == 0 else accent)
        ring_color.setAlpha(72 - index * 14)
        painter.setPen(_cosmetic_pen(ring_color, 1.15))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(ring)

    if focused and not selected:
        focus_color = QColor(palette.highlight().color())
        focus_color.setAlpha(190)
        painter.setPen(_cosmetic_pen(focus_color, 2.1, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(_living_cell_role_path(rect.adjusted(3.5, 3.5, -3.5, -3.5), role))
    return path


def _project_health_lines(projection: SpatialProjectNodeProjection) -> tuple[str, ...]:
    project = projection.source_view
    latest = project.latest_run
    run_line = "运行：暂无正式运行事实"
    result_line = "结果：NOT_AVAILABLE"
    freshness_line = "新鲜度：NOT_AVAILABLE"
    if latest is not None and latest.run_id:
        run_line = f"运行：{latest.lifecycle_state or 'UNKNOWN'} · {latest.run_id[:12]}"
        result_line = f"结果：{latest.terminal_reason or latest.lifecycle_state or 'UNKNOWN'}"
        freshness_line = (
            f"新鲜度：stale {latest.stale_subject_count} · unknown {latest.unknown_subject_count}"
        )
    issue_count = int(project.warning_count) + int(project.error_count)
    relation_line = f"显式关系：{projection.explicit_relation_count}"
    issue_line = f"诊断：警告 {project.warning_count} · 错误 {project.error_count} · 合计 {issue_count}"
    return run_line, result_line, freshness_line, relation_line, issue_line


def _draw_project_world_health_orbit(
    painter: QPainter,
    rect: QRectF,
    projection: SpatialProjectNodeProjection,
) -> None:
    """Paint a compact L0 health/relation summary from existing project facts."""

    palette = QApplication.palette()
    project = projection.source_view
    latest = project.latest_run
    center = QPointF(rect.center().x(), rect.center().y() + 8.0)
    radius = max(28.0, min(rect.width(), rect.height()) * 0.16)
    orbit = QRectF(center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0)
    orbit_color = QColor(palette.mid().color())
    orbit_color.setAlpha(105)
    painter.setPen(_cosmetic_pen(orbit_color, 1.2, Qt.DashLine))
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(orbit)

    nucleus = QColor("#67e8f9") if projection.orchestrator_available else QColor("#94a3b8")
    nucleus.setAlpha(165)
    painter.setPen(_cosmetic_pen(nucleus, 1.6))
    painter.setBrush(QBrush(QColor(nucleus.red(), nucleus.green(), nucleus.blue(), 46)))
    painter.drawEllipse(QRectF(center.x() - 13.0, center.y() - 10.0, 26.0, 20.0))

    status = str(getattr(latest, "lifecycle_state", "") or "IDLE") if latest is not None else "IDLE"
    issue_count = int(project.warning_count) + int(project.error_count)
    dots = (
        (center.x() - radius, center.y(), QColor("#60a5fa"), max(1, projection.explicit_relation_count)),
        (center.x() + radius, center.y(), QColor("#a78bfa"), max(1, len(project.modules))),
        (center.x(), center.y() + radius, QColor("#ef4444" if issue_count else "#34d399"), max(1, issue_count)),
    )
    painter.setPen(Qt.NoPen)
    for x, y, colour, count in dots:
        colour.setAlpha(185 if count else 70)
        painter.setBrush(QBrush(colour))
        dot_radius = min(7.0, 3.5 + float(min(count, 6)) * 0.45)
        painter.drawEllipse(QPointF(x, y), dot_radius, dot_radius)

    font = QFont(painter.font())
    font.setPointSize(max(7, font.pointSize() - 2))
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QPen(palette.text().color()))
    summary = (
        f"{status}  ·  关系 {projection.explicit_relation_count}  ·  "
        f"模块 {len(project.modules)}  ·  诊断 {issue_count}"
    )
    painter.drawText(
        QRectF(rect.left() + 18.0, rect.bottom() - 47.0, rect.width() - 36.0, 24.0),
        Qt.AlignCenter,
        summary,
    )


def _draw_project_summary_ecology(
    painter: QPainter,
    rect: QRectF,
    projection: SpatialProjectNodeProjection,
) -> None:
    """Paint only project-owned L1 facts around the authoritative child geometry.

    Real module objects are rendered separately at their saved structural-local
    positions.  The membrane may summarize project health, relations and resources,
    but it must never invent a nucleus, family slot or organelle marker.
    """

    palette = QApplication.palette()
    project = projection.source_view
    latest = project.latest_run
    status = (
        str(getattr(latest, "lifecycle_state", "") or "NO RUN")
        if latest is not None
        else "NO RUN"
    )
    result = (
        str(getattr(latest, "terminal_reason", "") or status)
        if latest is not None
        else "NOT_AVAILABLE"
    )
    issue_count = int(project.warning_count) + int(project.error_count)
    chips = (
        (f"RUN · {status}", QColor("#60a5fa")),
        (f"RESULT · {result}", QColor("#a78bfa")),
        (f"RELATION · {projection.explicit_relation_count}", QColor("#38bdf8")),
        (f"RESOURCE · {project.resource_count}", QColor("#f59e0b")),
        (f"ISSUE · {issue_count}", QColor("#ef4444" if issue_count else "#34d399")),
    )
    font = QFont(painter.font())
    font.setPointSize(max(7, font.pointSize() - 1))
    font.setBold(False)
    painter.setFont(font)
    available_width = max(1.0, rect.width() - 36.0)
    chip_width = max(64.0, available_width / float(len(chips)))
    chip_y = rect.bottom() - 39.0
    for index, (text, colour) in enumerate(chips):
        chip = QRectF(
            rect.left() + 18.0 + index * chip_width,
            chip_y,
            max(42.0, chip_width - 6.0),
            23.0,
        )
        fill = QColor(colour)
        fill.setAlpha(30)
        border = QColor(colour)
        border.setAlpha(145)
        painter.setBrush(QBrush(fill))
        painter.setPen(_cosmetic_pen(border, 1.0))
        painter.drawRoundedRect(chip, 8.0, 8.0)
        painter.setPen(QPen(palette.text().color()))
        painter.drawText(
            chip,
            Qt.AlignCenter,
            painter.fontMetrics().elidedText(
                text, Qt.ElideRight, max(20, int(chip.width() - 8))
            ),
        )


def _draw_role_glyph(
    painter: QPainter,
    role: StructuralVisualRole,
    rect: QRectF,
) -> None:
    token = semantic_token_for_role(role)
    colour = QColor(token.accent_hex)
    colour.setAlpha(175)
    painter.setPen(_cosmetic_pen(colour, 1.5))
    painter.setBrush(Qt.NoBrush)
    c = rect.center()
    if role is StructuralVisualRole.ORCHESTRATOR_NUCLEUS:
        painter.drawEllipse(QRectF(c.x() - 9.0, c.y() - 7.0, 18.0, 14.0))
        painter.drawEllipse(QRectF(c.x() - 4.0, c.y() - 3.0, 8.0, 6.0))
    elif role is StructuralVisualRole.PERCEPTION_ORGANELLE:
        painter.drawEllipse(QPointF(c.x() - 7.0, c.y()), 3.0, 3.0)
        painter.drawEllipse(QPointF(c.x(), c.y() - 4.0), 3.0, 3.0)
        painter.drawEllipse(QPointF(c.x() + 7.0, c.y()), 3.0, 3.0)
        painter.drawLine(QPointF(c.x() - 4.0, c.y() - 1.0), QPointF(c.x() - 2.0, c.y() - 3.0))
        painter.drawLine(QPointF(c.x() + 2.0, c.y() - 3.0), QPointF(c.x() + 4.0, c.y() - 1.0))
    elif role is StructuralVisualRole.EXECUTION_ORGANELLE:
        painter.drawLine(QPointF(c.x() - 9.0, c.y()), QPointF(c.x() + 6.0, c.y()))
        painter.drawLine(QPointF(c.x() + 2.0, c.y() - 5.0), QPointF(c.x() + 8.0, c.y()))
        painter.drawLine(QPointF(c.x() + 2.0, c.y() + 5.0), QPointF(c.x() + 8.0, c.y()))
    elif role is StructuralVisualRole.RESOURCE_ORGANELLE:
        for offset in (-5.0, 0.0, 5.0):
            painter.drawRoundedRect(QRectF(c.x() - 9.0, c.y() + offset - 2.0, 18.0, 4.0), 2.0, 2.0)
    elif role is StructuralVisualRole.RESULT_ORGANELLE:
        painter.drawLine(QPointF(c.x() - 7.0, c.y()), QPointF(c.x() - 1.0, c.y() + 6.0))
        painter.drawLine(QPointF(c.x() - 1.0, c.y() + 6.0), QPointF(c.x() + 8.0, c.y() - 6.0))
    elif role is StructuralVisualRole.RECOVERY_ORGANELLE:
        painter.drawArc(QRectF(c.x() - 9.0, c.y() - 8.0, 18.0, 16.0), 35 * 16, 285 * 16)
        painter.drawLine(QPointF(c.x() - 8.0, c.y() - 3.0), QPointF(c.x() - 10.0, c.y() + 3.0))
        painter.drawLine(QPointF(c.x() - 8.0, c.y() - 3.0), QPointF(c.x() - 2.0, c.y() - 2.0))


def _draw_drag_grip(painter: QPainter, rect: QRectF, role: StructuralVisualRole) -> None:
    colour = QColor(semantic_token_for_role(role).accent_hex)
    colour.setAlpha(150)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(colour))
    y = rect.bottom() - 12.0
    start = rect.center().x() - 12.5
    for row in range(2):
        for column in range(4):
            painter.drawEllipse(QPointF(start + column * 8.0, y - row * 6.0), 1.65, 1.65)


def _scene_item_blocks_pan(
    view: QGraphicsView,
    event: QMouseEvent,
) -> bool:
    """Return whether the hit item owns the pressed mouse button.

    QGraphicsView.itemAt() also returns presentation-only items whose accepted mouse
    buttons are Qt.NoButton.  Treating every visual hit as interactive made L3 ecology,
    trace cursors, aggregates and other readonly projections block manual canvas pan.
    Walk parents because a decorative child may sit inside an interactive container.
    """

    item = view.itemAt(event.position().toPoint())
    while item is not None:
        if bool(item.acceptedMouseButtons() & event.button()):
            return True
        item = item.parentItem()
    return False


def _spatial_pan_gesture_allowed(
    view: QGraphicsView,
    event: QMouseEvent,
    profile: CanvasInputProfile,
    *,
    space_pressed: bool,
) -> bool:
    if not shared_is_pan_gesture(
        profile,
        button=event.button(),
        modifiers=event.modifiers(),
        space_pressed=space_pressed,
    ):
        return False
    if profile.pan_button != "left":
        return True

    # Explicit left-button pan gestures (Alt/Control/Shift/Space according to the
    # selected profile) take precedence over Scene selection and runtime fact hits.
    # Only the unmodified blank-left-drag profile needs an empty/non-interactive hit.
    if profile.pan_modifier != "none":
        return True
    return not _scene_item_blocks_pan(view, event)


def _spatial_wheel_factor(
    profile: CanvasInputProfile,
    event: QWheelEvent,
    *,
    step: float = 1.12,
) -> float | None:
    if not should_zoom_wheel(profile, event.modifiers()):
        return None
    delta = stable_wheel_delta(event)
    if delta == 0:
        return None
    if profile.zoom_invert:
        delta = -delta
    return step if delta > 0 else 1.0 / step


def _curved_connection_path(
    source: QPointF,
    target: QPointF,
    *,
    curvature: float,
) -> QPainterPath:
    dx = target.x() - source.x()
    dy = target.y() - source.y()
    length = max(1.0, hypot(dx, dy))
    normal_x = -dy / length
    normal_y = dx / length
    bend = min(105.0, length * 0.18) * float(curvature)
    control_a = QPointF(
        source.x() + dx * 0.34 + normal_x * bend,
        source.y() + dy * 0.34 + normal_y * bend,
    )
    control_b = QPointF(
        source.x() + dx * 0.66 + normal_x * bend,
        source.y() + dy * 0.66 + normal_y * bend,
    )
    path = QPainterPath(source)
    path.cubicTo(control_a, control_b, target)
    return path


def _runtime_path_curvature(channel: SpatialRuntimeChannel, fact_layer: RuntimeFactLayer) -> float:
    base = {
        SpatialRuntimeChannel.EVIDENCE: -0.55,
        SpatialRuntimeChannel.INTENT: 0.45,
        SpatialRuntimeChannel.CONTROL: -0.30,
        SpatialRuntimeChannel.RESULT: 0.62,
        SpatialRuntimeChannel.PROJECT_ACTIVITY: 0.20,
    }[channel]
    if fact_layer is RuntimeFactLayer.RUNTIME_TOPOLOGY:
        return base * 0.55
    if fact_layer is RuntimeFactLayer.RUN_TRACE:
        return base
    if fact_layer is RuntimeFactLayer.FRESHNESS:
        return -0.72
    return base * 0.78


def _draw_path_arrowhead(
    painter: QPainter,
    path: QPainterPath,
    color: QColor,
    *,
    size: float = 7.0,
) -> None:
    end = path.pointAtPercent(1.0)
    before = path.pointAtPercent(0.965)
    dx = end.x() - before.x()
    dy = end.y() - before.y()
    length = max(1.0, hypot(dx, dy))
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    triangle = QPainterPath(end)
    triangle.lineTo(
        end.x() - ux * size + nx * size * 0.48,
        end.y() - uy * size + ny * size * 0.48,
    )
    triangle.lineTo(
        end.x() - ux * size - nx * size * 0.48,
        end.y() - uy * size - ny * size * 0.48,
    )
    triangle.closeSubpath()
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(color))
    painter.drawPath(triangle)


_ADMISSION_CATEGORY_DATA_KEY = 9101
_ADMISSION_ROLE_DATA_KEY = 9102


def _remember_item_admission_defaults(item: QGraphicsItem) -> None:
    if getattr(item, "_spatial_admission_defaults_remembered", False):
        return
    item._spatial_admission_defaults_remembered = True
    item._spatial_admission_mouse_buttons = item.acceptedMouseButtons()
    item._spatial_admission_focusable = bool(
        item.flags() & QGraphicsItem.ItemIsFocusable
    )
    item._spatial_admission_hover = bool(item.acceptHoverEvents())
    item._spatial_admission_tooltip = item.toolTip()
    item._spatial_admission_accessible_name = item.data(0)
    item._spatial_admission_accessible_description = item.data(1)


def _apply_spatial_object_admission(
    item: QGraphicsItem,
    decision: SpatialObjectAdmissionDecision,
    *,
    visible: bool | None = None,
    detail_level: str | None = None,
    opacity: float | None = None,
) -> None:
    """Apply the single semantic-band admission decision to one GUI item.

    The helper changes presentation and interaction only.  It never mutates the
    projection, saved layout, NavigationState, Blueprint or Runtime facts.
    """

    _remember_item_admission_defaults(item)
    # Projection update methods may refresh tooltip/accessibility facts while an
    # item is hidden.  Capture those authoritative presentation strings before
    # applying the next admission decision.
    if item.toolTip():
        item._spatial_admission_tooltip = item.toolTip()
    if item.data(0) is not None:
        item._spatial_admission_accessible_name = item.data(0)
    if item.data(1) is not None:
        item._spatial_admission_accessible_description = item.data(1)
    admitted_visible = decision.visible if visible is None else bool(visible)
    admitted_visible = bool(admitted_visible and decision.visible)
    item.setVisible(admitted_visible)
    item.setData(_ADMISSION_CATEGORY_DATA_KEY, decision.category.value)
    item.setData(_ADMISSION_ROLE_DATA_KEY, decision.role.value)
    item._semantic_detail_level = str(detail_level or decision.detail_level)
    item._diagnostic_presentation = decision.diagnostic_presentation.value
    item._semantic_diagnostic_density = decision.diagnostic_density.value
    item._semantic_materialization_cost_class = (
        decision.materialization_cost_class.value
    )
    item._semantic_interaction_authority = bool(
        admitted_visible and decision.role is SpatialPresentationRole.PRIMARY
    )
    # Keep the current tooltip admission on the item so authoritative projection
    # refreshes can update the stored tooltip without reopening an interaction
    # surface while the same object is supporting context.
    item._semantic_tooltip_enabled = bool(
        admitted_visible and decision.tooltip_enabled
    )

    interactive = bool(admitted_visible and decision.interactive)
    item.setAcceptedMouseButtons(
        item._spatial_admission_mouse_buttons if interactive else Qt.NoButton
    )
    item.setAcceptHoverEvents(
        bool(interactive and item._spatial_admission_hover)
    )
    item.setFlag(
        QGraphicsItem.ItemIsFocusable,
        bool(interactive and decision.focusable and item._spatial_admission_focusable),
    )
    item.setToolTip(
        item._spatial_admission_tooltip
        if admitted_visible and decision.tooltip_enabled
        else ""
    )
    if admitted_visible and decision.accessibility_exposed:
        item.setData(0, item._spatial_admission_accessible_name)
        item.setData(1, item._spatial_admission_accessible_description)
    else:
        item.setData(0, None)
        item.setData(1, None)

    if opacity is None:
        opacity = decision.presentation_opacity
    item.setOpacity(float(opacity if admitted_visible else 1.0))
    item.update()


class _SpatialEditingRelationLineItem(QGraphicsLineItem):
    """Editing-only relation layer with source-specific static styling."""

    def __init__(self, projection) -> None:
        super().__init__()
        self.projection = projection
        self._emphasized = False
        self._context_scale = 1.0
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.EDITING_RELATION])
        self._refresh_tooltip()
        self._apply_pen()

    @property
    def visual_layer(self) -> SpatialVisualLayer:
        return SpatialVisualLayer.EDITING_RELATION

    def set_projection(self, projection) -> None:
        self.projection = projection
        self._refresh_tooltip()
        self._apply_pen()

    def set_emphasized(self, emphasized: bool) -> None:
        emphasized = bool(emphasized)
        if emphasized == self._emphasized:
            return
        self._emphasized = emphasized
        self._apply_pen()
        self.update()

    def set_context_scale(self, scale: float) -> None:
        normalized = max(0.18, min(1.0, float(scale)))
        if abs(normalized - self._context_scale) <= 1e-6:
            return
        self._context_scale = normalized
        self._apply_pen()
        self.update()

    def _refresh_tooltip(self) -> None:
        relation = self.projection
        self.setToolTip(
            f"编辑关系 · {relation.relation_kind.value}\n"
            f"source={relation.source_kind}:{relation.source_identity}\n"
            f"provenance={relation.provenance}\n"
            "editing-only · compiled=false · runtime=false"
        )

    def _apply_pen(self) -> None:
        token = editing_relation_visual_token(self.projection.relation_kind)
        color = QColor(token.color_hex)
        context_scale = 1.0 if self._emphasized else self._context_scale
        color.setAlphaF(min(1.0, token.opacity * context_scale * (1.55 if self._emphasized else 1.0)))
        pen = QPen(color, token.width * context_scale * (1.35 if self._emphasized else 1.0))
        pen.setCosmetic(True)
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern(list(token.dash_pattern))
        self.setPen(pen)

    def _path(self) -> QPainterPath:
        line = self.line()
        token = editing_relation_visual_token(self.projection.relation_kind)
        return _curved_connection_path(
            line.p1(),
            line.p2(),
            curvature=token.curvature,
        )

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt override
        return self._path().boundingRect().adjusted(-7.0, -7.0, 7.0, 7.0)

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802 - Qt override
        del option, widget
        token = editing_relation_visual_token(self.projection.relation_kind)
        path = self._path()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(self.pen())
        painter.drawPath(path)
        color = self.pen().color()
        source = path.pointAtPercent(0.0)
        target = path.pointAtPercent(1.0)
        painter.setPen(_cosmetic_pen(color, 1.0))
        painter.setBrush(QBrush(QColor(QApplication.palette().base().color())))
        painter.drawEllipse(source, 3.0, 3.0)
        if token.terminal_marker == "diamond":
            diamond = QPainterPath(QPointF(target.x(), target.y() - 4.0))
            diamond.lineTo(target.x() + 4.0, target.y())
            diamond.lineTo(target.x(), target.y() + 4.0)
            diamond.lineTo(target.x() - 4.0, target.y())
            diamond.closeSubpath()
            painter.drawPath(diamond)
        elif token.terminal_marker == "chevron":
            _draw_path_arrowhead(painter, path, color, size=6.0)
        else:
            painter.drawEllipse(target, 3.0, 3.0)


class _SpatialReferenceEndpointItem(QGraphicsObject):
    """Readonly endpoint for one explicit Workspace resource reference."""

    def __init__(self, projection: SpatialReferenceEndpointProjection) -> None:
        super().__init__()
        self.projection = projection
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.EDITING_RELATION] + 0.5)
        self.update_projection(projection)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-42.0, -20.0, 84.0, 40.0)

    def update_projection(self, projection: SpatialReferenceEndpointProjection) -> None:
        self.prepareGeometryChange()
        self.projection = projection
        self.setPos(projection.anchor_x, projection.anchor_y)
        self.setToolTip(
            f"资源引用端点 · {projection.label}\n"
            f"source={projection.source_identity}\n"
            "editing-only · runtime=false"
        )
        self.update()

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        state = self.projection.projection_state
        color = QColor("#F3B562")
        if state is SpatialRelationProjectionState.STALE:
            color = QColor("#E8C04F")
        elif state in {SpatialRelationProjectionState.MISSING, SpatialRelationProjectionState.INVALID}:
            color = QColor("#FF6B7A")
        painter.setPen(_cosmetic_pen(color, 1.4))
        painter.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 42)))
        diamond = QPainterPath(QPointF(0.0, -10.0))
        diamond.lineTo(12.0, 0.0)
        diamond.lineTo(0.0, 10.0)
        diamond.lineTo(-12.0, 0.0)
        diamond.closeSubpath()
        painter.drawPath(diamond)
        label = self.projection.label
        if len(label) > 18:
            label = label[:15] + "…"
        painter.setPen(QPen(QApplication.palette().text().color()))
        painter.drawText(QRectF(-42.0, 12.0, 84.0, 18.0), Qt.AlignHCenter | Qt.AlignTop, label)


class _SpatialRelationDiagnosticItem(QGraphicsObject):
    """Visible fail-closed marker for invalid/missing Workspace relation facts."""

    def __init__(self, projection: SpatialEditingRelationDiagnosticProjection) -> None:
        super().__init__()
        self.projection = projection
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.FAILURE])
        self.setToolTip(f"{projection.code}\n{projection.message}\nrelation={projection.relation_id}")

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-9.0, -9.0, 18.0, 18.0)

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        color = QColor("#E8C04F")
        if self.projection.projection_state in {
            SpatialRelationProjectionState.INVALID, SpatialRelationProjectionState.MISSING
        }:
            color = QColor("#FF5B67")
        painter.setPen(_cosmetic_pen(color, 1.5))
        painter.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 55)))
        painter.drawEllipse(self.boundingRect())
        painter.drawText(self.boundingRect(), Qt.AlignCenter, "!")


class _SpatialRuntimeMicroNodeItem(QGraphicsObject):
    """Bounded readonly runtime node for formal facts without an editing anchor."""

    def __init__(self, projection: SpatialRuntimeEntityProjection) -> None:
        super().__init__()
        self.projection = projection
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.RUNTIME_TOPOLOGY])
        self.setToolTip(self._tooltip())

    def _tooltip(self) -> str:
        return (
            f"{self.projection.binding_kind.value} · {self.projection.label}\n"
            f"{self.projection.detail}\nsource={self.projection.source_identity}\n"
            f"diagnostic={self.projection.diagnostic_code or 'none'}"
        )

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-34.0, -16.0, 68.0, 32.0)

    def update_projection(self, projection: SpatialRuntimeEntityProjection) -> None:
        self.projection = projection
        self.setToolTip(self._tooltip())
        self.update()

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        color = _runtime_color(self.projection.channel, self.projection.state)
        if self.projection.binding_kind is RuntimeProjectionBindingKind.UNMAPPED:
            color = QColor("#FF6B7A")
        painter.setPen(_cosmetic_pen(color, 1.3))
        painter.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 36)))
        painter.drawRoundedRect(self.boundingRect(), 8.0, 8.0)
        label = self.projection.label or self.projection.source_kind
        if len(label) > 16:
            label = label[:13] + "…"
        painter.setPen(QPen(QApplication.palette().text().color()))
        painter.drawText(self.boundingRect(), Qt.AlignCenter, label)


class _SpatialRuntimeLineItem(QGraphicsLineItem):
    """Read-only visual projection of one authoritative runtime path."""

    def __init__(self, projection: SpatialRuntimePathProjection) -> None:
        super().__init__()
        self.projection = projection
        self._dash_offset = 0.0
        self._motion_enabled = True
        self._blocked_by_failure = False
        self._blocked_reason = ""
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self._refresh_visual_layer()
        self._refresh_tooltip()
        self._apply_pen()

    @property
    def fact_layer(self) -> RuntimeFactLayer:
        return self.projection.fact_layer

    @property
    def visual_layer(self) -> SpatialVisualLayer:
        if self._blocked_by_failure or self.visual_state in {
            RuntimeVisualState.FAULT_ORIGIN,
            RuntimeVisualState.INVALID,
        }:
            return SpatialVisualLayer.FAILURE
        return visual_layer_for_runtime_fact(self.fact_layer)

    @property
    def visual_state(self) -> RuntimeVisualState:
        if self._blocked_by_failure:
            return RuntimeVisualState.BLOCKED_DOWNSTREAM
        return self.projection.visual_state or RuntimeVisualState.IDLE

    @property
    def animated(self) -> bool:
        return (
            self._motion_enabled
            and self.visual_state is RuntimeVisualState.ACTIVE
            and not self._blocked_by_failure
        )

    def _refresh_visual_layer(self) -> None:
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[self.visual_layer])

    def set_motion_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._motion_enabled:
            return
        self._motion_enabled = enabled
        if not enabled:
            self._dash_offset = 0.0
        self._apply_pen()
        self.update()

    def set_blocked_by_failure(self, blocked: bool, reason: str = "") -> None:
        blocked = bool(blocked)
        reason = str(reason or "")
        if blocked == self._blocked_by_failure and reason == self._blocked_reason:
            return
        self._blocked_by_failure = blocked
        self._blocked_reason = reason
        self._refresh_visual_layer()
        self._refresh_tooltip()
        self._apply_pen()
        self.update()

    def _refresh_tooltip(self) -> None:
        text = (
            f"{self.projection.label}\n{self.projection.detail}\n"
            f"layer={self.fact_layer.value} · visual={self.visual_state.value}\n"
            f"run_id={self.projection.run_id}\n"
            f"source={self.projection.source_kind}:{self.projection.source_identity}"
        )
        if self._blocked_by_failure:
            text += f"\nBLOCKED_DOWNSTREAM: {self._blocked_reason}"
        self.setToolTip(text)

    def set_projection(self, projection: SpatialRuntimePathProjection) -> None:
        self.projection = projection
        self._refresh_visual_layer()
        self._refresh_tooltip()
        self._apply_pen()
        self.update()

    def advance_signal(self) -> None:
        if not self.animated:
            return
        self._dash_offset = (self._dash_offset - 1.0) % 24.0
        self._apply_pen()
        self.update()

    def _apply_pen(self) -> None:
        projection = self.projection
        visual_state = self.visual_state
        color = (
            QColor("#697382")
            if visual_state is RuntimeVisualState.BLOCKED_DOWNSTREAM
            else _runtime_color(projection.channel, projection.state)
        )
        if visual_state is RuntimeVisualState.FAULT_ORIGIN:
            color = QColor("#ff5364")
        elif visual_state is RuntimeVisualState.INVALID:
            color = QColor("#ff6d7d")
        elif visual_state is RuntimeVisualState.REFUSED:
            color = QColor("#f1a94e")
        elif visual_state is RuntimeVisualState.STALE:
            color = QColor("#e6bd48")
        width = 2.2
        if visual_state in {RuntimeVisualState.ACTIVE, RuntimeVisualState.FAULT_ORIGIN}:
            width = 3.4
        elif self.fact_layer is RuntimeFactLayer.RUNTIME_TOPOLOGY:
            width = 2.7
        pen = QPen(color, width)
        pen.setCosmetic(True)
        if visual_state in {RuntimeVisualState.BLOCKED_DOWNSTREAM, RuntimeVisualState.STALE}:
            pen.setStyle(Qt.CustomDashLine)
            pen.setDashPattern([7.0, 5.0])
        elif visual_state in {
            RuntimeVisualState.PAUSED,
            RuntimeVisualState.CANCELLED,
            RuntimeVisualState.PREEMPTED,
            RuntimeVisualState.WAITING_FOR_INPUT,
        }:
            pen.setStyle(Qt.DotLine)
        elif visual_state is RuntimeVisualState.ACTIVE:
            if self._motion_enabled:
                pen.setStyle(Qt.CustomDashLine)
                if self.fact_layer is RuntimeFactLayer.RUN_TRACE:
                    pen.setDashPattern([3.0, 5.0])
                else:
                    pen.setDashPattern([7.0, 4.0])
                pen.setDashOffset(self._dash_offset)
            else:
                pen.setStyle(Qt.SolidLine)
        else:
            pen.setStyle(Qt.SolidLine)
        self.setPen(pen)

    def _path(self) -> QPainterPath:
        line = self.line()
        return _curved_connection_path(
            line.p1(),
            line.p2(),
            curvature=_runtime_path_curvature(
                self.projection.channel,
                self.fact_layer,
            ),
        )

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt override
        return self._path().boundingRect().adjusted(-11.0, -11.0, 11.0, 11.0)

    def shape(self) -> QPainterPath:  # noqa: N802 - Qt override
        stroker = QPainterPathStroker()
        stroker.setWidth(14.0)
        return stroker.createStroke(self._path())

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802 - Qt override
        del option, widget
        path = self._path()
        visual_state = self.visual_state
        primary = QColor(self.pen().color())
        underlay = QColor("#111820")
        underlay.setAlpha(185)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(_cosmetic_pen(underlay, self.pen().widthF() + 3.2))
        painter.drawPath(path)

        if visual_state is RuntimeVisualState.FAULT_ORIGIN:
            neutral = QColor("#687382")
            neutral.setAlpha(160)
            painter.setPen(_cosmetic_pen(neutral, 2.0, Qt.DashLine))
            painter.drawPath(path)
            fault_path = QPainterPath(path.pointAtPercent(0.0))
            for index in range(1, 9):
                point = path.pointAtPercent(index / 20.0)
                fault_path.lineTo(point)
            painter.setPen(_cosmetic_pen(primary, 4.0))
            painter.drawPath(fault_path)
        else:
            painter.setPen(self.pen())
            painter.drawPath(path)

        if visual_state is RuntimeVisualState.ACTIVE and self._motion_enabled:
            phase = (self._dash_offset % 24.0) / 24.0
            painter.setPen(Qt.NoPen)
            glow = QColor(primary)
            glow.setAlpha(210)
            painter.setBrush(QBrush(glow))
            for offset in (0.0, 0.29, 0.58):
                point = path.pointAtPercent((phase + offset) % 0.92)
                painter.drawEllipse(point, 2.6, 2.6)
        elif visual_state is RuntimeVisualState.SUCCEEDED:
            point = path.pointAtPercent(1.0)
            painter.setPen(_cosmetic_pen(primary, 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(point, 5.0, 5.0)
        elif visual_state is RuntimeVisualState.PAUSED:
            point = path.pointAtPercent(0.52)
            painter.setPen(_cosmetic_pen(primary, 2.0))
            painter.drawLine(point.x() - 3.0, point.y() - 5.0, point.x() - 3.0, point.y() + 5.0)
            painter.drawLine(point.x() + 3.0, point.y() - 5.0, point.x() + 3.0, point.y() + 5.0)
        elif visual_state in {RuntimeVisualState.CANCELLED, RuntimeVisualState.PREEMPTED}:
            point = path.pointAtPercent(0.82)
            painter.setPen(_cosmetic_pen(primary, 2.2))
            painter.drawLine(point.x() - 5.0, point.y() - 5.0, point.x() + 5.0, point.y() + 5.0)
            painter.drawLine(point.x() - 5.0, point.y() + 5.0, point.x() + 5.0, point.y() - 5.0)

        if visual_state not in {
            RuntimeVisualState.BLOCKED_DOWNSTREAM,
            RuntimeVisualState.FAULT_ORIGIN,
            RuntimeVisualState.CANCELLED,
            RuntimeVisualState.PREEMPTED,
        }:
            _draw_path_arrowhead(painter, path, primary, size=7.0)



class _SpatialTopologyChannelLineItem(QGraphicsLineItem):
    """Current Runtime Topology rail for one selected run."""

    def __init__(self, projection: RuntimeTopologyChannelProjection) -> None:
        super().__init__()
        self.projection = projection
        self._cursor_highlighted = False
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.RUNTIME_TOPOLOGY])
        self._refresh()

    def set_projection(self, projection: RuntimeTopologyChannelProjection) -> None:
        self.projection = projection
        self._refresh()

    def set_cursor_highlighted(self, highlighted: bool) -> None:
        if bool(highlighted) == self._cursor_highlighted:
            return
        self._cursor_highlighted = bool(highlighted)
        self._refresh()

    def _refresh(self) -> None:
        color = _runtime_color(SpatialRuntimeChannel.CONTROL, self.projection.state)
        if self._cursor_highlighted:
            color = QColor("#f3cf68")
        pen = QPen(color, 3.6 if self._cursor_highlighted else 2.15)
        pen.setCosmetic(True)
        pen.setStyle(Qt.SolidLine)
        self.setPen(pen)
        self.setToolTip(
            f"{self.projection.label}\n"
            f"CURRENT Runtime Topology · {self.projection.source_edge_id}\n"
            f"{self.projection.source_node_id} → {self.projection.target_node_id}\n"
            "只表示当前 topology snapshot，不表示历史 topology。"
        )
        self.update()

    def _path(self) -> QPainterPath:
        line = self.line()
        return _curved_connection_path(line.p1(), line.p2(), curvature=-0.18)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._path().boundingRect().adjusted(-120.0, -28.0, 120.0, 28.0)

    def shape(self) -> QPainterPath:  # noqa: N802
        stroker = QPainterPathStroker()
        stroker.setWidth(15.0)
        return stroker.createStroke(self._path())

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        path = self._path()
        color = QColor(self.pen().color())
        underlay = QColor("#10171f")
        underlay.setAlpha(210)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(_cosmetic_pen(underlay, self.pen().widthF() + 4.0))
        painter.drawPath(path)
        painter.setPen(self.pen())
        painter.drawPath(path)
        _draw_path_arrowhead(painter, path, color, size=7.5)
        midpoint = path.pointAtPercent(0.50)
        label = self.projection.label
        if len(label) > 25:
            label = label[:22] + "…"
        font = QFont(painter.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(label) + 14.0
        rect = QRectF(midpoint.x() - width / 2.0, midpoint.y() - 9.0, width, 18.0)
        fill = QColor("#17232d")
        fill.setAlpha(235)
        painter.setPen(_cosmetic_pen(color, 1.0))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 6.0, 6.0)
        painter.setPen(QPen(QApplication.palette().text().color()))
        painter.drawText(rect, Qt.AlignCenter, label)


class _SpatialTraceEventLineItem(QGraphicsLineItem):
    """One bounded Run Trace event pulse linked by explicit identities only."""

    def __init__(self, projection: RuntimeTraceEventProjection) -> None:
        super().__init__()
        self.projection = projection
        self._cursor_selected = False
        self._dash_offset = 0.0
        self._motion_enabled = True
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.RUN_TRACE])
        self._refresh()

    @property
    def animated(self) -> bool:
        return self._motion_enabled and self.projection.state is SpatialRuntimeState.ACTIVE

    def set_projection(self, projection: RuntimeTraceEventProjection) -> None:
        self.projection = projection
        self._refresh()

    def set_cursor_selected(self, selected: bool) -> None:
        if bool(selected) == self._cursor_selected:
            return
        self._cursor_selected = bool(selected)
        self._refresh()

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)
        if not self._motion_enabled:
            self._dash_offset = 0.0
        self._refresh()

    def advance_signal(self) -> None:
        if not self.animated:
            return
        self._dash_offset = (self._dash_offset - 1.0) % 20.0
        self._refresh()

    def _refresh(self) -> None:
        color = _runtime_color(SpatialRuntimeChannel.RESULT, self.projection.state)
        if self._cursor_selected:
            color = QColor("#ffffff")
        pen = QPen(color, 3.2 if self._cursor_selected else 1.75)
        pen.setCosmetic(True)
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([2.5, 5.0])
        if self.animated:
            pen.setDashOffset(self._dash_offset)
        self.setPen(pen)
        self.setToolTip(
            f"{self.projection.label}\n{self.projection.detail}\n"
            f"run_id={self.projection.run_id}\n"
            "Trace cursor 仅过滤事件并高亮当前节点/边；不重建历史 topology。"
        )
        self.update()

    def _path(self) -> QPainterPath:
        line = self.line()
        return _curved_connection_path(line.p1(), line.p2(), curvature=0.52)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._path().boundingRect().adjusted(-120.0, -28.0, 120.0, 28.0)

    def shape(self) -> QPainterPath:  # noqa: N802
        stroker = QPainterPathStroker()
        stroker.setWidth(15.0)
        return stroker.createStroke(self._path())

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        path = self._path()
        color = QColor(self.pen().color())
        underlay = QColor("#11161d")
        underlay.setAlpha(180)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(_cosmetic_pen(underlay, self.pen().widthF() + 3.4))
        painter.drawPath(path)
        painter.setPen(self.pen())
        painter.drawPath(path)
        _draw_path_arrowhead(painter, path, color, size=6.5)
        midpoint = path.pointAtPercent(0.63)
        label = self.projection.label
        if len(label) > 27:
            label = label[:24] + "…"
        font = QFont(painter.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(label) + 14.0
        rect = QRectF(midpoint.x() - width / 2.0, midpoint.y() - 9.0, width, 18.0)
        fill = QColor("#211d2d")
        fill.setAlpha(235)
        painter.setPen(_cosmetic_pen(color, 1.0))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 6.0, 6.0)
        painter.setPen(QPen(QApplication.palette().text().color()))
        painter.drawText(rect, Qt.AlignCenter, label)


class _SpatialDiagnosticPathLineItem(QGraphicsLineItem):
    """Scene-first explicit downstream diagnostic path.

    These paths are derived only from authoritative topology edges and binding
    identities. They never infer causality from display text or event timing.
    """

    def __init__(self, projection: SceneDiagnosticPath) -> None:
        super().__init__()
        self.projection = projection
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.FAILURE] + 0.4)
        self._refresh()

    def set_projection(self, projection: SceneDiagnosticPath) -> None:
        self.projection = projection
        self._refresh()

    def _refresh(self) -> None:
        color = QColor("#707b89")
        if self.projection.status is DiagnosticStatus.FAULT_ORIGIN:
            color = QColor("#ff5364")
        elif self.projection.status is DiagnosticStatus.STALE:
            color = QColor("#e6bd48")
        pen = QPen(color, 2.4)
        pen.setCosmetic(True)
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([8.0, 5.0])
        self.setPen(pen)
        self.setToolTip(
            f"{self.projection.status.value} · {self.projection.relation.value}\n"
            f"{self.projection.source_identity} → {self.projection.target_identity}\n"
            "显式 topology downstream；不是时间顺序推断。"
        )
        self.update()

    def _path(self) -> QPainterPath:
        line = self.line()
        return _curved_connection_path(line.p1(), line.p2(), curvature=0.10)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._path().boundingRect().adjusted(-18.0, -18.0, 18.0, 18.0)

    def shape(self) -> QPainterPath:  # noqa: N802
        stroker = QPainterPathStroker()
        stroker.setWidth(15.0)
        return stroker.createStroke(self._path())

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        path = self._path()
        underlay = QColor("#111820")
        underlay.setAlpha(205)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(_cosmetic_pen(underlay, self.pen().widthF() + 3.6))
        painter.drawPath(path)
        painter.setPen(self.pen())
        painter.drawPath(path)
        _draw_path_arrowhead(painter, path, QColor(self.pen().color()), size=7.0)
        midpoint = path.pointAtPercent(0.55)
        label = "BLOCKED_DOWNSTREAM"
        font = QFont(painter.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(label) + 14.0
        rect = QRectF(midpoint.x() - width / 2.0, midpoint.y() - 9.0, width, 18.0)
        fill = QColor("#1b2027")
        fill.setAlpha(238)
        painter.setPen(_cosmetic_pen(QColor(self.pen().color()), 1.0))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 6.0, 6.0)
        painter.setPen(QPen(QApplication.palette().text().color()))
        painter.drawText(rect, Qt.AlignCenter, label)


class _SpatialTraceCursorItem(QGraphicsObject):
    def __init__(self) -> None:
        super().__init__()
        self._text = ""
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setZValue(SPATIAL_VISUAL_LAYER_Z[SpatialVisualLayer.READONLY_STATUS])
        self.hide()

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0.0, 0.0, 360.0, 64.0)

    def set_snapshot(self, snapshot: RuntimeSpatialChannelsSnapshot | None) -> None:
        cursor = snapshot.cursor if snapshot is not None else None
        if cursor is None or cursor.selected_sequence is None:
            self._text = ""
            self.hide()
            return
        self._text = (
            f"TRACE CURSOR #{cursor.selected_sequence} · {cursor.selected_event}\n"
            "仅高亮当前拓扑中的显式身份 · HISTORICAL_TOPOLOGY_NOT_AVAILABLE"
        )
        self.setToolTip(cursor.diagnostic_message)
        self.show()
        self.update()

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        rect = self.boundingRect().adjusted(1.0, 1.0, -1.0, -1.0)
        painter.setPen(_cosmetic_pen(QColor("#d7b85a"), 1.2))
        fill = QColor("#201d16")
        fill.setAlpha(235)
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 10.0, 10.0)
        painter.setPen(QPen(QApplication.palette().text().color()))
        painter.drawText(rect.adjusted(10.0, 6.0, -10.0, -6.0), Qt.AlignLeft | Qt.AlignVCenter, self._text)


PROJECT_SEMANTIC_CANVAS_CONTRACT = (
    "editing_only_qgraphics_spatial_project_canvas_shared_project_navigation_store_v0_1"
)



def _qrect_projection(rect: QRectF) -> SpatialRectProjection:
    return SpatialRectProjection(rect.x(), rect.y(), rect.width(), rect.height())


def _qrect_from_projection(rect: SpatialRectProjection) -> QRectF:
    return QRectF(rect.x, rect.y, rect.width, rect.height)


class _SpatialStructuralContentItem(QGraphicsObject):
    """Transform-only owner for project-local structural coordinates.

    ``ProjectSpatialLayout.module.anchor`` is expressed relative to the project's
    structural origin, not relative to the project item's local (0, 0).  This
    non-painting child supplies that one coordinate transform for every
    project-local structural visual.  It owns no selection, navigation, runtime,
    persistence, or hit-test semantics.
    """

    def __init__(
        self,
        project_id: str,
        offset_x: float,
        offset_y: float,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._project_id = str(project_id)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsFocusable, False)
        self.setData(0, "project structural origin transform")
        self.set_origin_offset(offset_x, offset_y)

    @property
    def project_id(self) -> str:
        return self._project_id

    def set_origin_offset(self, x: float, y: float) -> None:
        target = QPointF(float(x), float(y))
        if self.pos() != target:
            self.setPos(target)

    def boundingRect(self) -> QRectF:  # noqa: N802 - transform-only item
        return QRectF()

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del painter, option, widget


class _SpatialProjectItem(QGraphicsObject):
    selected_project = Signal(str)
    activated_project = Signal(str)
    hovered_project = Signal(str)
    position_previewed = Signal(str, float, float)
    position_commit_requested = Signal(str, float, float)
    position_cancelled = Signal(str)

    def __init__(
        self,
        projection: SpatialProjectNodeProjection,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._projection = projection
        self._project_view = projection.source_view
        self._badge = self._project_view.status_badge
        self._semantic_band = SemanticZoomBand.WORLD_OVERVIEW
        self._unified_semantic_band: UnifiedSemanticZoomBand | None = None
        self._selected = False
        self._dimmed = False
        self._hovered = False
        self._runtime_entity: SpatialRuntimeEntityProjection | None = None
        self._fact_motion = _FactMotionController()
        self._drag_origin: QPointF | None = None
        self._drag_active = False
        self._projection_update_active = False
        self.setPos(projection.anchor_x, projection.anchor_y)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setFlag(QGraphicsItem.ItemIsFocusable, True)
        self.setFlag(QGraphicsItem.ItemIsMovable, False)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setToolTip(
            f"{projection.identity.display_name}\n双击或按 Enter 进入项目"
        )

    @property
    def project_id(self) -> str:
        return self._projection.identity.project_id

    @property
    def visual_role(self) -> StructuralVisualRole:
        return self._projection.visual_role

    @property
    def membrane_role(self) -> StructuralVisualRole:
        return self._projection.membrane_role

    @property
    def runtime_entity(self) -> SpatialRuntimeEntityProjection | None:
        return self._runtime_entity

    @property
    def drag_handle_visible(self) -> bool:
        return bool(self.flags() & QGraphicsItem.ItemIsMovable) and (
            self._selected or self._hovered or self.hasFocus()
        )

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt override
        return QRectF(
            self._projection.membrane_offset_x,
            self._projection.membrane_offset_y,
            self._projection.width,
            self._projection.height,
        )

    def shape(self) -> QPainterPath:  # noqa: N802 - Qt override
        return _living_cell_role_path(
            self.boundingRect().adjusted(2.0, 2.0, -2.0, -2.0),
            self._projection.membrane_role,
        )

    def update_projection(self, projection: SpatialProjectNodeProjection) -> None:
        geometry_changed = (
            projection.width != self._projection.width
            or projection.height != self._projection.height
            or projection.membrane_offset_x != self._projection.membrane_offset_x
            or projection.membrane_offset_y != self._projection.membrane_offset_y
        )
        if geometry_changed:
            self.prepareGeometryChange()
        self._projection = projection
        self._project_view = projection.source_view
        self.setToolTip(
            f"{projection.identity.display_name}\n"
            f"{projection.membrane_role.value} · 双击或按 Enter 进入项目"
        )
        self._projection_update_active = True
        try:
            self.setPos(projection.anchor_x, projection.anchor_y)
        finally:
            self._projection_update_active = False
        self.update()

    def set_layout_authoring_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if not enabled and self._drag_active:
            origin = QPointF(self._drag_origin or self.pos())
            self._projection_update_active = True
            try:
                self.setPos(origin)
            finally:
                self._projection_update_active = False
            self._drag_active = False
            self._drag_origin = None
            self.position_cancelled.emit(self.project_id)
        self.setFlag(QGraphicsItem.ItemIsMovable, enabled)
        self.setCursor(QCursor(Qt.OpenHandCursor if enabled else Qt.ArrowCursor))
        self.update()

    def set_transient_position(self, x: float, y: float) -> None:
        target = QPointF(float(x), float(y))
        if self.pos() == target:
            return
        self._projection_update_active = True
        try:
            self.setPos(target)
        finally:
            self._projection_update_active = False

    def set_status_badge(self, badge: ReadonlyStatusBadge) -> None:
        if badge == self._badge:
            return
        self._badge = badge
        self.update()

    @property
    def fact_motion_active(self) -> bool:
        return self._fact_motion.active

    def set_fact_motion_context(
        self, *, reduced_motion: bool, selected_run_visible: bool
    ) -> None:
        self._fact_motion.set_enabled(
            motion_allowed(
                self._fact_motion.projection,
                reduced_motion=bool(reduced_motion),
                selected_run_visible=bool(selected_run_visible),
            )
        )
        self.update()

    def advance_fact_motion(self) -> bool:
        changed = self._fact_motion.advance()
        if changed:
            self.update()
        return changed

    def set_runtime_entity(self, entity: SpatialRuntimeEntityProjection | None) -> None:
        if entity == self._runtime_entity:
            return
        self._runtime_entity = entity
        self._fact_motion.set_runtime_entity(entity)
        self.update()

    def set_semantic_band(self, band: SemanticZoomBand) -> None:
        if band is self._semantic_band:
            return
        self._semantic_band = band
        self.update()

    def set_unified_semantic_band(
        self, band: UnifiedSemanticZoomBand | None
    ) -> None:
        if band is self._unified_semantic_band:
            return
        self._unified_semantic_band = band
        self.update()

    def set_visual_selection(self, selected: bool, dimmed: bool) -> None:
        if selected == self._selected and dimmed == self._dimmed:
            return
        self._selected = bool(selected)
        self._dimmed = bool(dimmed)
        # Project items own the structural-content parent.  QGraphicsItem opacity
        # propagates to children, so dimming the project item itself also dimmed
        # every real module, L3/L4 projection and diagnostic below it.  Keep the
        # owner transform fully opaque and apply any shell dimming locally in paint.
        if self.opacity() != 1.0:
            self.setOpacity(1.0)
        self.update()

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del widget
        screen_lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(
            painter.worldTransform()
        )
        palette = QApplication.palette()
        rect = self.boundingRect().adjusted(5.0, 5.0, -5.0, -5.0)
        display_detail = str(
            getattr(self, "_semantic_detail_level", "project_summary")
        )
        deep_project_context = display_detail in {
            "project_context_shell",
            "module_focus_project_context",
            "distant_project_context",
        }
        shell_opacity = 0.52 if self._dimmed else 1.0
        if deep_project_context:
            # The project item is also the ancestor of the authoritative structural
            # content tree.  Deep-context de-emphasis must therefore stay local to
            # this paint call; changing QGraphicsItem.opacity would multiply every
            # module, L3 ecology and L4 node below the membrane.  Keep the shell
            # readable without turning the entire active project into a ghost.
            deep_shell_opacity = {
                "project_context_shell": 0.22,
                "module_focus_project_context": 0.16,
                "distant_project_context": 0.12,
            }.get(display_detail, 0.16)
            painter.save()
            painter.setOpacity(shell_opacity * deep_shell_opacity)
            _draw_living_cell_surface(
                painter,
                rect,
                self._projection.membrane_role,
                selected=False,
                focused=False,
            )
            painter.restore()
        else:
            painter.save()
            painter.setOpacity(shell_opacity)
            _draw_living_cell_surface(
                painter,
                rect,
                self._projection.membrane_role,
                selected=self._selected,
                focused=self.hasFocus(),
            )
            painter.restore()
            # Child modules own every module/organelle visual.  The membrane paints
            # project identity and project-level facts only, including for an empty
            # project; no preset slots, seeds or family-position template exists.
        if self._runtime_entity is not None:
            runtime_color = _runtime_color(
                self._runtime_entity.channel,
                self._runtime_entity.state,
            )
            painter.setBrush(Qt.NoBrush)
            painter.setPen(_cosmetic_pen(runtime_color, 3.2))
            painter.drawPath(
                _living_cell_role_path(
                    rect.adjusted(6.0, 6.0, -6.0, -6.0),
                    self._projection.membrane_role,
                )
            )
            _draw_fact_motion_overlay(
                painter,
                rect,
                self._projection.membrane_role,
                color=runtime_color,
                controller=self._fact_motion,
            )

        title_font = QFont(painter.font())
        title_font.setBold(True)
        title_font.setPointSize(max(11, title_font.pointSize() + 2))
        painter.setFont(title_font)
        painter.setPen(QPen(palette.text().color()))
        title_rect = QRectF(rect.left() + 22.0, rect.top() + 18.0, rect.width() - 44.0, 34.0)
        if screen_lod < 0.30:
            return
        title_text = painter.fontMetrics().elidedText(
            self._projection.identity.display_name,
            Qt.ElideRight,
            max(24, int(title_rect.width())),
        )
        painter.drawText(
            title_rect,
            Qt.AlignLeft | Qt.AlignVCenter,
            title_text,
        )

        if display_detail in {
            "project_context_shell",
            "module_focus_project_context",
            "distant_project_context",
        }:
            # In L2+ the project membrane is only spatial memory around the
            # primary module/node subject.  Do not keep painting another full
            # project card behind the deeper band.
            return

        badge_rect = QRectF(rect.right() - 112.0, rect.top() + 17.0, 92.0, 28.0)
        painter.setPen(QPen(palette.mid().color()))
        painter.setBrush(QBrush(palette.alternateBase().color()))
        painter.drawRoundedRect(badge_rect, 10.0, 10.0)
        badge_font = QFont(painter.font())
        badge_font.setPointSize(max(8, badge_font.pointSize() - 1))
        badge_font.setBold(False)
        painter.setFont(badge_font)
        painter.setPen(QPen(palette.text().color()))
        painter.drawText(
            badge_rect,
            Qt.AlignCenter,
            self._badge.label or self._badge.status,
        )

        if self._runtime_entity is not None:
            runtime_color = _runtime_color(
                self._runtime_entity.channel,
                self._runtime_entity.state,
            )
            painter.setPen(QPen(runtime_color))
            runtime_font = QFont(painter.font())
            runtime_font.setPointSize(max(7, runtime_font.pointSize() - 2))
            painter.setFont(runtime_font)
            painter.drawText(
                QRectF(rect.left() + 22.0, rect.bottom() - 28.0, rect.width() - 44.0, 20.0),
                Qt.AlignLeft | Qt.AlignVCenter,
                _runtime_state_label(self._runtime_entity),
            )

        overview = display_detail == "world_cell"
        if overview:
            if screen_lod >= 0.38:
                _draw_project_world_health_orbit(painter, rect, self._projection)
            if self.drag_handle_visible:
                _draw_drag_grip(painter, rect, self._projection.membrane_role)
            return

        project = self._project_view
        detail_font = QFont(painter.font())
        detail_font.setPointSize(max(8, detail_font.pointSize()))
        painter.setFont(detail_font)
        painter.setPen(QPen(palette.text().color()))
        path_text = project.identity.project_path or "<内存项目>"
        if deep_project_context:
            if display_detail == "project_context_shell":
                summary = (
                    f"L2 项目生态 · 模块 {len(project.modules)} · "
                    f"关系 {self._projection.explicit_relation_count} · "
                    f"总控 {'AVAILABLE' if self._projection.orchestrator_available else 'NOT_AVAILABLE'}"
                )
                painter.drawText(
                    QRectF(rect.left() + 28.0, rect.top() + 54.0, rect.width() - 56.0, 28.0),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    summary,
                )
            if self.drag_handle_visible:
                _draw_drag_grip(painter, rect, self._projection.membrane_role)
            return
        _draw_project_summary_ecology(painter, rect, self._projection)
        path_font = QFont(painter.font())
        path_font.setPointSize(max(7, path_font.pointSize() - 1))
        painter.setFont(path_font)
        painter.setPen(QPen(palette.mid().color()))
        painter.drawText(
            QRectF(rect.left() + 26.0, rect.top() + 49.0, rect.width() - 52.0, 18.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            painter.fontMetrics().elidedText(path_text, Qt.ElideMiddle, max(40, int(rect.width() - 54.0))),
        )
        if self.drag_handle_visible:
            _draw_drag_grip(painter, rect, self._projection.membrane_role)

    def itemChange(self, change, value):  # noqa: N802 - Qt override
        result = super().itemChange(change, value)
        if (
            change == QGraphicsItem.ItemPositionHasChanged
            and self._drag_active
            and not self._projection_update_active
        ):
            point = self.pos()
            self.position_previewed.emit(self.project_id, point.x(), point.y())
        return result

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.selected_project.emit(self.project_id)
            if bool(self.flags() & QGraphicsItem.ItemIsMovable):
                self._drag_origin = QPointF(self.pos())
                self._drag_active = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().mouseReleaseEvent(event)
        if event.button() != Qt.LeftButton or not self._drag_active:
            return
        origin = QPointF(self._drag_origin or self.pos())
        current = QPointF(self.pos())
        self._drag_active = False
        self._drag_origin = None
        if (current - origin).manhattanLength() <= 1e-9:
            self.position_cancelled.emit(self.project_id)
            return
        self.position_commit_requested.emit(self.project_id, current.x(), current.y())

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key_Escape and self._drag_active:
            origin = QPointF(self._drag_origin or self.pos())
            self._projection_update_active = True
            try:
                self.setPos(origin)
            finally:
                self._projection_update_active = False
            self._drag_active = False
            self._drag_origin = None
            self.ungrabMouse()
            self.position_cancelled.emit(self.project_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            self.activated_project.emit(self.project_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.update()
        super().focusOutEvent(event)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._hovered = True
        self.update()
        self.hovered_project.emit(self.project_id)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._hovered = False
        self.update()
        self.hovered_project.emit("")
        super().hoverLeaveEvent(event)


class _SpatialAggregateItem(QGraphicsObject):
    """Non-interactive, presentation-only summary for culled spatial objects."""

    def __init__(
        self, aggregate_id: str, label: str, count: int, parent: QGraphicsItem | None = None
    ) -> None:
        super().__init__(parent)
        self.aggregate_id = str(aggregate_id)
        self._label = str(label)
        self._count = max(0, int(count))
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsFocusable, False)
        self.setZValue(-0.5)
        self.setToolTip(f"{self._label}：{self._count} 个对象已在当前视口聚合")

    def update_summary(self, label: str, count: int, x: float, y: float) -> None:
        self._label = str(label)
        self._count = max(0, int(count))
        self.setPos(float(x) - 70.0, float(y) - 38.0)
        self.setToolTip(f"{self._label}：{self._count} 个对象已在当前视口聚合")
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt override
        return QRectF(0.0, 0.0, 140.0, 76.0)

    def paint(self, painter, option, widget=None) -> None:
        del option, widget
        palette = QApplication.palette()
        rect = self.boundingRect().adjusted(2.0, 2.0, -2.0, -2.0)
        fill = QColor(palette.alternateBase().color())
        fill.setAlpha(190)
        painter.setBrush(QBrush(fill))
        painter.setPen(_cosmetic_pen(QColor(palette.mid().color()), 1.5, Qt.DashLine))
        painter.drawRoundedRect(rect, 22.0, 22.0)
        font = QFont(painter.font())
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QPen(palette.text().color()))
        painter.drawText(
            rect.adjusted(8.0, 6.0, -8.0, -6.0),
            Qt.AlignCenter | Qt.TextWordWrap,
            f"{self._label}\n{self._count} 个",
        )


class ProjectSemanticCanvas(QGraphicsView):
    """Project-space renderer only; it owns neither navigation routes nor runtime facts."""

    project_selected = Signal(str)
    project_activated = Signal(str)
    viewport_snapshot_changed = Signal(object)
    interaction_snapshot_changed = Signal(object)
    project_position_previewed = Signal(str, float, float)
    project_position_commit_requested = Signal(str, float, float)
    project_position_cancelled = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ProjectSemanticCanvas")
        self.setAccessibleName("项目空间画布")
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.setViewportUpdateMode(QGraphicsView.MinimalViewportUpdate)
        self.setCacheMode(QGraphicsView.CacheBackground)
        self.setOptimizationFlag(QGraphicsView.DontSavePainterState, True)
        self.setOptimizationFlag(QGraphicsView.DontAdjustForAntialiasing, True)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().installEventFilter(self)

        self._viewport_store = SpatialViewportStore()
        self._interaction_store = SpatialInteractionStore()
        self._projection: SpatialSceneProjection | None = None
        self._project_nodes_by_id: dict[str, SpatialProjectNodeProjection] = {}
        self._items: dict[str, _SpatialProjectItem] = {}
        self._aggregate_items: dict[str, _SpatialAggregateItem] = {}
        self._last_project_materialization_plan = SpatialMaterializationPlan(0, (), (), ())
        self._project_status_badges: dict[str, ReadonlyStatusBadge] = {}
        self._transient_project_positions: dict[str, tuple[float, float]] = {}
        self._runtime_overlay_rejected_updates = 0
        self._runtime_overlay_coalesced_updates = 0
        self._materialization_refresh_count = 0
        self._closed = False
        self._layout_authoring_enabled = False
        self._pending_status: SpatialStatusOverlaySnapshot | None = None
        self._pending_runtime_overlays: tuple[SpatialRuntimeOverlaySnapshot, ...] | None = None
        self._runtime_overlays: dict[str, SpatialRuntimeOverlaySnapshot] = {}
        self.input_profile = get_preset("automation_default")
        self._space_pressed = False
        self._display_preferences = SpatialDisplayPreferences()
        self._runtime_overlay_timer = QTimer(self)
        self._runtime_overlay_timer.setSingleShot(True)
        self._runtime_overlay_timer.setInterval(self._display_preferences.overlay_coalesce_ms)
        self._runtime_overlay_timer.timeout.connect(self._apply_pending_runtime_overlays)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(self._display_preferences.status_coalesce_ms)
        self._status_timer.timeout.connect(self._apply_pending_status)
        self._hud_refresh_timer = QTimer(self)
        self._hud_refresh_timer.setSingleShot(True)
        self._hud_refresh_timer.setInterval(self._display_preferences.hud_refresh_coalesce_ms)
        self._hud_refresh_timer.timeout.connect(self._refresh_navigation_hud)
        self._materialization_timer = QTimer(self)
        self._materialization_timer.setSingleShot(True)
        self._materialization_timer.setInterval(
            self._display_preferences.materialization_coalesce_ms
        )
        self._materialization_timer.timeout.connect(self._refresh_spatial_materialization)
        self._manual_pan_active = False
        self._pan_button_name = ""
        self._last_pan_pos = QPoint()
        self._initial_view_applied = False
        self._viewport_history = SpatialViewportHistoryStore(capacity=32)
        self._viewport_history_timer = QTimer(self)
        self._viewport_history_timer.setSingleShot(True)
        self._viewport_history_timer.setInterval(650)
        self._wheel_anchor_view: QPoint | None = None
        self._wheel_anchor_scene: QPointF | None = None
        self._viewport_history_timer.timeout.connect(self._finish_wheel_zoom_gesture)
        self._navigation_hud = SpatialNavigationHud(self.viewport())
        self._navigation_hud.history_back_requested.connect(self.restore_previous_viewport)
        self._navigation_hud.history_forward_requested.connect(self.restore_next_viewport)
        self._navigation_hud.camera_center_requested.connect(self._center_from_minimap)
        self._apply_viewport_snapshot(self._viewport_store.snapshot())
        self._position_navigation_hud()

    @property
    def viewport_snapshot(self) -> SpatialViewportSnapshot:
        return self._viewport_store.snapshot()

    @property
    def interaction_snapshot(self):
        return self._interaction_store.snapshot()

    @property
    def scene_projection(self) -> SpatialSceneProjection | None:
        return self._projection

    @property
    def viewport_history_snapshot(self):
        return self._viewport_history.snapshot()

    @property
    def minimap_snapshot(self):
        return self._navigation_hud.minimap.snapshot

    @property
    def project_item_count(self) -> int:
        return len(self._items)

    @property
    def source_project_count(self) -> int:
        return len(self._project_nodes_by_id)

    @property
    def aggregate_item_count(self) -> int:
        return len(self._aggregate_items)

    @property
    def scene_visual_item_count(self) -> int:
        return len(self.scene().items())

    @property
    def active_timer_count(self) -> int:
        timers = (
            self._runtime_overlay_timer,
            self._status_timer,
            self._hud_refresh_timer,
            self._viewport_history_timer,
            self._materialization_timer,
        )
        return sum(1 for timer in timers if timer.isActive())

    def performance_snapshot(self) -> Mapping[str, int]:
        return {
            "source_projects": self.source_project_count,
            "materialized_projects": self.project_item_count,
            "aggregates": self.aggregate_item_count,
            "scene_items": self.scene_visual_item_count,
            "materialization_refreshes": self._materialization_refresh_count,
            "runtime_updates_coalesced": self._runtime_overlay_coalesced_updates,
            "runtime_updates_rejected": self._runtime_overlay_rejected_updates,
            "active_timers": self.active_timer_count,
        }

    def _runtime_paths_visible(self) -> bool:
        """Whether readonly runtime entities may be attached to Scene items.

        Standalone historical canvases keep their existing behavior.  The unified
        product canvas overrides this with the current SameSpaceMode projection so a
        later materialization refresh cannot reintroduce runtime hit targets in EDIT.
        """

        return True

    def set_input_profile(self, profile: CanvasInputProfile) -> None:
        self.input_profile = profile
        self.setToolTip(f"画布平移：{profile.label}")

    def set_spatial_display_preferences(
        self, preferences: SpatialDisplayPreferences
    ) -> None:
        self._display_preferences = preferences.normalized()
        self._runtime_overlay_timer.setInterval(
            self._display_preferences.overlay_coalesce_ms
        )
        self._status_timer.setInterval(self._display_preferences.status_coalesce_ms)
        self._hud_refresh_timer.setInterval(
            self._display_preferences.hud_refresh_coalesce_ms
        )
        self._materialization_timer.setInterval(
            self._display_preferences.materialization_coalesce_ms
        )
        self._schedule_spatial_materialization_refresh()
        self.viewport().update()

    def _schedule_navigation_hud_refresh(self) -> None:
        if (
            self.isVisible()
            and not self._closed
            and not self._hud_refresh_timer.isActive()
        ):
            self._hud_refresh_timer.start()

    def _project_pinned_ids(self) -> tuple[str, ...]:
        interaction = self._interaction_store.snapshot()
        return tuple(
            identity
            for identity in (
                interaction.selected_identity,
                interaction.camera_focus_target,
            )
            if identity in self._project_nodes_by_id
        )

    def _project_materialization_plan(self) -> SpatialMaterializationPlan:
        viewport = self._viewport_scene_rect()
        candidates = (
            SpatialCandidate(
                identity=project_id,
                x=node.membrane_scene_x,
                y=node.membrane_scene_y,
                width=node.width,
                height=node.height,
            )
            for project_id, node in self._project_nodes_by_id.items()
        )
        return build_spatial_materialization_plan(
            candidates,
            viewport_x=viewport.x,
            viewport_y=viewport.y,
            viewport_width=max(1.0, viewport.width),
            viewport_height=max(1.0, viewport.height),
            maximum_items=self._display_preferences.max_materialized_projects,
            pinned_ids=self._project_pinned_ids(),
            margin_ratio=self._display_preferences.culling_margin_ratio,
            max_aggregate_items=self._display_preferences.max_aggregate_items,
        )

    def _sync_project_aggregate_items(
        self, plan: SpatialMaterializationPlan
    ) -> None:
        incoming_ids = {item.aggregate_id for item in plan.aggregates}
        for aggregate_id in tuple(self._aggregate_items):
            if aggregate_id not in incoming_ids:
                item = self._aggregate_items.pop(aggregate_id)
                self.scene().removeItem(item)
                item.deleteLater()
        for aggregate in plan.aggregates:
            item = self._aggregate_items.get(aggregate.aggregate_id)
            if item is None:
                item = _SpatialAggregateItem(
                    aggregate.aggregate_id, "聚合项目", aggregate.count
                )
                self.scene().addItem(item)
                self._aggregate_items[aggregate.aggregate_id] = item
            item.update_summary(
                "聚合项目",
                aggregate.count,
                aggregate.center_x,
                aggregate.center_y,
            )

    def _refresh_project_materialization(self) -> None:
        plan = self._project_materialization_plan()
        incoming_ids = set(plan.materialized_ids)
        for project_id in tuple(self._items):
            if project_id not in incoming_ids:
                item = self._items.pop(project_id)
                self.scene().removeItem(item)
                item.deleteLater()
        for project_id in plan.materialized_ids:
            node = self._project_nodes_by_id.get(project_id)
            if node is None:
                continue
            item = self._items.get(project_id)
            if item is None:
                item = _SpatialProjectItem(node)
                item.selected_project.connect(self._select_project)
                item.activated_project.connect(self.project_activated)
                item.hovered_project.connect(self._hover_project)
                item.position_previewed.connect(self._preview_project_position)
                item.position_commit_requested.connect(
                    self._commit_project_position_preview
                )
                item.position_cancelled.connect(self._cancel_project_position_preview)
                item.set_layout_authoring_enabled(self._layout_authoring_enabled)
                self.scene().addItem(item)
                self._items[project_id] = item
            else:
                item.update_projection(node)
            badge = self._project_status_badges.get(project_id)
            if badge is not None:
                item.set_status_badge(badge)
            runtime_snapshot = self._runtime_overlays.get(project_id)
            item.set_runtime_entity(
                runtime_snapshot.project_entity
                if (self._runtime_paths_visible() and runtime_snapshot is not None)
                else None
            )
        self._sync_project_aggregate_items(plan)
        self._last_project_materialization_plan = plan
        self._materialization_refresh_count += 1
        self.setAccessibleDescription(
            f"项目空间，共 {plan.source_count} 个项目；当前呈现 "
            f"{len(plan.materialized_ids)} 个，聚合 {len(plan.culled_ids)} 个。"
        )

    def _refresh_spatial_materialization(self) -> None:
        if self._closed:
            return
        self._refresh_project_materialization()
        self._ensure_pan_extent(self._viewport_store.snapshot())
        self._sync_item_visual_state()
        self._refresh_navigation_hud()
        self.viewport().update()

    def _schedule_spatial_materialization_refresh(self) -> None:
        if self._closed:
            return
        if not self.isVisible():
            return
        if not self._materialization_timer.isActive():
            self._materialization_timer.start()

    def set_scene_projection(self, projection: SpatialSceneProjection) -> None:
        if projection.editing_relations:
            # Project relations remain editing-only and are projected elsewhere.
            pass
        self._projection = projection
        self._project_nodes_by_id = {
            node.identity.project_id: node for node in projection.projects
        }
        self._transient_project_positions.clear()
        self._refresh_project_materialization()
        self._ensure_pan_extent(self._viewport_store.snapshot())
        self._sync_item_visual_state()
        if not self._initial_view_applied and self._project_nodes_by_id:
            self._initial_view_applied = True
            center = _qrect_from_projection(self._content_scene_rect()).center()
            self.centerOn(center)
            actual = self.mapToScene(self.viewport().rect().center())
            snapshot = self._viewport_store.update(
                center_x=actual.x(),
                center_y=actual.y(),
            )
            self.viewport_snapshot_changed.emit(snapshot)
            self._refresh_project_materialization()
            self._commit_viewport_history("initial")
        self._refresh_navigation_hud()

    def set_layout_authoring_enabled(self, enabled: bool) -> None:
        self._layout_authoring_enabled = bool(enabled)
        for item in self._items.values():
            item.set_layout_authoring_enabled(self._layout_authoring_enabled)

    def cancel_project_layout_preview(self) -> None:
        projection = self._projection
        if projection is None:
            return
        by_id = {node.identity.project_id: node for node in projection.projects}
        for project_id, item in self._items.items():
            node = by_id.get(project_id)
            if node is not None:
                item.set_transient_position(node.anchor_x, node.anchor_y)
        self._transient_project_positions.clear()
        self._refresh_navigation_hud()

    def _preview_project_position(
        self,
        project_id: str,
        x: float,
        y: float,
    ) -> None:
        self._transient_project_positions[str(project_id)] = (float(x), float(y))
        self.project_position_previewed.emit(project_id, float(x), float(y))
        self._refresh_navigation_hud()

    def _commit_project_position_preview(
        self,
        project_id: str,
        x: float,
        y: float,
    ) -> None:
        self._transient_project_positions[str(project_id)] = (float(x), float(y))
        self.project_position_commit_requested.emit(project_id, float(x), float(y))

    def _cancel_project_position_preview(self, project_id: str) -> None:
        self._transient_project_positions.pop(str(project_id), None)
        self.project_position_cancelled.emit(project_id)
        self._refresh_navigation_hud()

    def _effective_runtime_overlays(self) -> dict[str, SpatialRuntimeOverlaySnapshot]:
        """Return the overlay set that the next observable Scene state will use.

        Pending overlays have already passed monotonic revision validation and are
        authoritative while the coalescing timer is waiting.  Consumers that must
        validate a synchronously supplied dependent snapshot (for example Failure
        drilldown) must not read only the previously committed dictionary.
        """

        if self._pending_runtime_overlays is None:
            return dict(self._runtime_overlays)
        return {item.project_id: item for item in self._pending_runtime_overlays}

    def _effective_runtime_overlay(
        self, project_id: str
    ) -> SpatialRuntimeOverlaySnapshot | None:
        return self._effective_runtime_overlays().get(str(project_id or ""))

    def _on_effective_runtime_overlays_changed(self) -> None:
        """Hook for subclasses with dependent read-only Scene projections."""

    def set_runtime_overlays(self, snapshots) -> None:
        current = self._effective_runtime_overlays()
        filtered: list[SpatialRuntimeOverlaySnapshot] = []
        for snapshot in snapshots:
            if not snapshot.accepted:
                continue
            previous = current.get(snapshot.project_id)
            rejected = False
            if previous is not None and previous.run_id == snapshot.run_id:
                previous_revision = (
                    int(previous.view_revision),
                    int(previous.trace_revision),
                    int(previous.topology_revision),
                )
                incoming_revision = (
                    int(snapshot.view_revision),
                    int(snapshot.trace_revision),
                    int(snapshot.topology_revision),
                )
                rejected = any(
                    incoming < existing
                    for incoming, existing in zip(
                        incoming_revision, previous_revision, strict=True
                    )
                ) or (previous.terminal and not snapshot.terminal)
            if rejected:
                self._runtime_overlay_rejected_updates += 1
                if previous is not None:
                    filtered.append(previous)
                continue
            filtered.append(snapshot)
        self._pending_runtime_overlays = tuple(filtered)
        self._on_effective_runtime_overlays_changed()
        if self._runtime_overlay_timer.isActive():
            self._runtime_overlay_coalesced_updates += 1
        elif self.isVisible() and not self._closed:
            self._runtime_overlay_timer.start()

    def _apply_pending_runtime_overlays(self) -> None:
        snapshots = self._pending_runtime_overlays
        self._pending_runtime_overlays = None
        if snapshots is None:
            return
        self._runtime_overlays = {item.project_id: item for item in snapshots}
        for project_id, item in self._items.items():
            snapshot = self._runtime_overlays.get(project_id)
            item.set_runtime_entity(
                snapshot.project_entity
                if (self._runtime_paths_visible() and snapshot is not None)
                else None
            )
        self.viewport().update()
        self._refresh_navigation_hud()

    def set_status_overlay(self, snapshot: SpatialStatusOverlaySnapshot) -> None:
        self._pending_status = snapshot
        if self.isVisible() and not self._closed and not self._status_timer.isActive():
            self._status_timer.start()

    def _apply_pending_status(self) -> None:
        snapshot = self._pending_status
        self._pending_status = None
        if snapshot is None:
            return
        status_by_id: Mapping[str, ReadonlyStatusBadge] = {
            status.project_id: status.badge for status in snapshot.projects
        }
        self._project_status_badges = dict(status_by_id)
        for project_id, item in self._items.items():
            badge = status_by_id.get(project_id)
            if badge is not None:
                item.set_status_badge(badge)
        self.viewport().update()

    def selected_project_id(self) -> str:
        return self._interaction_store.snapshot().selected_identity

    def activate_selected_project(self) -> bool:
        project_id = self.selected_project_id()
        if not project_id or project_id not in self._project_nodes_by_id:
            return False
        self.project_activated.emit(project_id)
        return True

    def focus_selected_project(self) -> bool:
        project_id = self.selected_project_id()
        node = self._project_nodes_by_id.get(project_id)
        if node is None:
            return False
        interaction = self._interaction_store.focus_camera_on(project_id)
        self.interaction_snapshot_changed.emit(interaction)
        target_zoom = max(1.0, self._viewport_store.snapshot().zoom)
        center = QPointF(node.structural_origin_x, node.structural_origin_y)
        snapshot = self._viewport_store.update(
            center_x=center.x(),
            center_y=center.y(),
            zoom=target_zoom,
        )
        self._apply_viewport_snapshot(snapshot)
        self._refresh_spatial_materialization()
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("focus")
        return True

    def reset_world_view(self) -> None:
        rect = _qrect_from_projection(self._content_scene_rect())
        center = rect.center() if rect.isValid() else QPointF(0.0, 0.0)
        snapshot = self._viewport_store.update(
            center_x=center.x(),
            center_y=center.y(),
            zoom=0.62,
        )
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("reset")

    def _select_project(self, project_id: str) -> None:
        interaction = self._interaction_store.select(project_id)
        self._refresh_project_materialization()
        self._sync_item_visual_state()
        self.project_selected.emit(project_id)
        self.interaction_snapshot_changed.emit(interaction)
        self._refresh_navigation_hud()

    def _hover_project(self, project_id: str) -> None:
        interaction = self._interaction_store.hover(project_id)
        self.interaction_snapshot_changed.emit(interaction)

    def _sync_item_visual_state(self) -> None:
        selected = self._interaction_store.snapshot().selected_identity
        band = self._viewport_store.snapshot().semantic_band
        for project_id, item in self._items.items():
            item.set_semantic_band(band)
            item.set_visual_selection(
                project_id == selected,
                bool(selected and project_id != selected),
            )

    def _content_scene_rect(self) -> SpatialRectProjection:
        if self._project_nodes_by_id:
            nodes = tuple(self._project_nodes_by_id.values())
            left = min(
                self._transient_project_positions.get(
                    node.identity.project_id, (node.anchor_x, node.anchor_y)
                )[0] + node.membrane_offset_x
                for node in nodes
            )
            top = min(
                self._transient_project_positions.get(
                    node.identity.project_id, (node.anchor_x, node.anchor_y)
                )[1] + node.membrane_offset_y
                for node in nodes
            )
            right = max(
                self._transient_project_positions.get(
                    node.identity.project_id, (node.anchor_x, node.anchor_y)
                )[0] + node.membrane_offset_x + node.width
                for node in nodes
            )
            bottom = max(
                self._transient_project_positions.get(
                    node.identity.project_id, (node.anchor_x, node.anchor_y)
                )[1] + node.membrane_offset_y + node.height
                for node in nodes
            )
            return SpatialRectProjection(left, top, right - left, bottom - top)
        rect = self.scene().itemsBoundingRect()
        if not rect.isValid() or rect.isEmpty():
            return SpatialRectProjection(-100.0, -100.0, 200.0, 200.0)
        return _qrect_projection(rect)

    def _ensure_pan_extent(self, snapshot: SpatialViewportSnapshot) -> None:
        existing_qrect = self.scene().sceneRect()
        existing = (
            _qrect_projection(existing_qrect)
            if existing_qrect.isValid() and not existing_qrect.isEmpty()
            else None
        )
        expanded = expanded_spatial_scene_rect(
            content_rect=self._content_scene_rect(),
            center_x=snapshot.center_x,
            center_y=snapshot.center_y,
            viewport_width_px=self.viewport().width(),
            viewport_height_px=self.viewport().height(),
            zoom=snapshot.zoom,
            existing_rect=existing,
        )
        self.scene().setSceneRect(_qrect_from_projection(expanded))

    def _apply_viewport_snapshot(self, snapshot: SpatialViewportSnapshot) -> None:
        self._ensure_pan_extent(snapshot)
        self.setTransform(QTransform.fromScale(snapshot.zoom, snapshot.zoom))
        self.centerOn(snapshot.center_x, snapshot.center_y)
        self._sync_item_visual_state()
        self._position_navigation_hud()
        self._refresh_navigation_hud()

    def _viewport_scene_rect(self) -> SpatialRectProjection:
        rect = self.mapToScene(self.viewport().rect()).boundingRect()
        return SpatialRectProjection(rect.x(), rect.y(), rect.width(), rect.height())

    def _refresh_navigation_hud(self) -> None:
        projection = self._projection
        if projection is None:
            self._navigation_hud.set_minimap_snapshot(None)
            self._navigation_hud.set_history_snapshot(self._viewport_history.snapshot())
            return
        failed_ids = []
        runtime_revision = 0
        for overlay in self._runtime_overlays.values():
            runtime_revision = max(runtime_revision, int(overlay.view_revision))
            entity = overlay.project_entity
            if entity is not None and entity.state is SpatialRuntimeState.FAILED:
                failed_ids.append(entity.visual_entity_id)
        minimap_projection = projection
        if self._transient_project_positions:
            minimap_projection = replace(
                projection,
                projects=tuple(
                    replace(
                        node,
                        anchor_x=self._transient_project_positions.get(
                            node.identity.project_id,
                            (node.anchor_x, node.anchor_y),
                        )[0],
                        anchor_y=self._transient_project_positions.get(
                            node.identity.project_id,
                            (node.anchor_x, node.anchor_y),
                        )[1],
                    )
                    for node in projection.projects
                ),
            )
        minimap = build_project_minimap_snapshot(
            minimap_projection,
            viewport_rect=self._viewport_scene_rect(),
            interaction=self._interaction_store.snapshot(),
            failed_visual_entity_ids=failed_ids,
            viewport_revision=self._viewport_store.snapshot().viewport_revision,
            runtime_revision=runtime_revision,
        )
        self._navigation_hud.set_minimap_snapshot(minimap)
        self._navigation_hud.set_history_snapshot(self._viewport_history.snapshot())

    def _commit_viewport_history(self, reason: str) -> None:
        viewport = self._viewport_store.snapshot()
        if reason == "zoom":
            band = getattr(viewport.semantic_band, "value", str(viewport.semantic_band))
            if not zoom_history_checkpoint_is_meaningful(
                self._viewport_history.snapshot(),
                surface=SpatialViewportSurface.PROJECT_WORLD,
                scope_id="project-world",
                zoom=viewport.zoom,
                semantic_band=band,
            ):
                self._refresh_navigation_hud()
                return
        viewport_history_record_from_snapshot(
            self._viewport_history,
            surface=SpatialViewportSurface.PROJECT_WORLD,
            scope_id="project-world",
            viewport=viewport,
            interaction=self._interaction_store.snapshot(),
            reason=reason,
        )
        self._refresh_navigation_hud()

    def _restore_history_entry(self, entry) -> bool:
        if entry is None or entry.surface is not SpatialViewportSurface.PROJECT_WORLD:
            return False
        if entry.scope_id != "project-world":
            return False
        snapshot = self._viewport_store.update(
            center_x=entry.center_x,
            center_y=entry.center_y,
            zoom=entry.zoom,
        )
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._refresh_navigation_hud()
        return True

    def restore_previous_viewport(self) -> bool:
        return self._restore_history_entry(self._viewport_history.back())

    def restore_next_viewport(self) -> bool:
        return self._restore_history_entry(self._viewport_history.forward())

    def _center_from_minimap(self, x: float, y: float) -> None:
        snapshot = self._viewport_store.update(center_x=x, center_y=y)
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("minimap")

    def _position_navigation_hud(self) -> None:
        hud = self._navigation_hud
        hud.adjustSize()
        margin = 12
        hud.move(
            max(margin, self.viewport().width() - hud.width() - margin),
            max(margin, self.viewport().height() - hud.height() - margin),
        )
        hud.show()
        hud.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._ensure_pan_extent(self._viewport_store.snapshot())
        self._position_navigation_hud()
        self._schedule_spatial_materialization_refresh()
        self._refresh_navigation_hud()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt override
        if watched is self.viewport() and event.type() in {QEvent.Resize, QEvent.Show}:
            QTimer.singleShot(0, self._position_navigation_hud)
        return super().eventFilter(watched, event)

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802 - Qt override
        super().scrollContentsBy(dx, dy)
        self._position_navigation_hud()
        self._schedule_spatial_materialization_refresh()

    def _finish_wheel_zoom_gesture(self) -> None:
        self._wheel_anchor_view = None
        self._wheel_anchor_scene = None
        self._commit_viewport_history("zoom")

    def _fixed_wheel_gesture_anchor(self, event: QWheelEvent) -> tuple[QPoint, QPointF]:
        anchor_view = event.position().toPoint()
        current_view = self._wheel_anchor_view
        if (
            current_view is None
            or self._wheel_anchor_scene is None
            or (anchor_view - current_view).manhattanLength() > 2
            or not self._viewport_history_timer.isActive()
        ):
            self._wheel_anchor_view = QPoint(anchor_view)
            self._wheel_anchor_scene = QPointF(self.mapToScene(anchor_view))
        return QPoint(self._wheel_anchor_view), QPointF(self._wheel_anchor_scene)

    def _apply_anchored_wheel_zoom(self, event: QWheelEvent, factor: float):
        current = self._viewport_store.snapshot()
        target_zoom = clamped_zoom_target(
            current_zoom=current.zoom,
            factor=factor,
            minimum=MIN_SPATIAL_ZOOM,
            maximum=MAX_SPATIAL_ZOOM,
        )
        if target_zoom is None:
            return current

        anchor_view, anchor_before = self._fixed_wheel_gesture_anchor(event)
        snapshot = self._viewport_store.update(zoom=target_zoom)

        previous_anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        try:
            self.setTransform(QTransform.fromScale(snapshot.zoom, snapshot.zoom))
        finally:
            self.setTransformationAnchor(previous_anchor)

        anchor_after = self.mapToScene(anchor_view)
        center_after = self.mapToScene(self.viewport().rect().center())
        target = anchored_zoom_center(
            anchor_before_x=anchor_before.x(),
            anchor_before_y=anchor_before.y(),
            anchor_after_x=anchor_after.x(),
            anchor_after_y=anchor_after.y(),
            center_after_x=center_after.x(),
            center_after_y=center_after.y(),
        )
        snapshot = self._viewport_store.update(center_x=target.x, center_y=target.y)
        self._ensure_pan_extent(snapshot)
        self.centerOn(snapshot.center_x, snapshot.center_y)

        # QGraphicsView centers through integer scrollbars. Record the camera that
        # Qt actually achieved, but never issue a second centerOn() for the same
        # unrepresentable sub-pixel target. The fixed gesture anchor prevents that
        # one-pixel quantization from accumulating across wheel events.
        actual_center = self.mapToScene(self.viewport().rect().center())
        snapshot = self._viewport_store.update(
            center_x=actual_center.x(),
            center_y=actual_center.y(),
        )

        self._sync_item_visual_state()
        self._position_navigation_hud()
        self._schedule_spatial_materialization_refresh()
        self._schedule_navigation_hud_refresh()
        self._viewport_history_timer.start()
        return snapshot

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        factor = _spatial_wheel_factor(self.input_profile, event)
        if factor is None:
            super().wheelEvent(event)
            return
        snapshot = self._apply_anchored_wheel_zoom(event, factor)
        self.viewport_snapshot_changed.emit(snapshot)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if _spatial_pan_gesture_allowed(
            self,
            event,
            self.input_profile,
            space_pressed=self._space_pressed,
        ):
            self._manual_pan_active = True
            self._pan_button_name = shared_button_name(event.button())
            self._last_pan_pos = event.position().toPoint()
            self.viewport().setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if self._manual_pan_active:
            current = event.position().toPoint()
            delta = current - self._last_pan_pos
            self._last_pan_pos = current
            targets = grab_pan_scroll_targets(
                horizontal_value=self.horizontalScrollBar().value(),
                vertical_value=self.verticalScrollBar().value(),
                delta_x=delta.x(),
                delta_y=delta.y(),
            )
            self.horizontalScrollBar().setValue(targets.horizontal)
            self.verticalScrollBar().setValue(targets.vertical)
            center = self.mapToScene(self.viewport().rect().center())
            snapshot = self._viewport_store.update(
                center_x=center.x(),
                center_y=center.y(),
            )
            self._ensure_pan_extent(snapshot)
            self.viewport_snapshot_changed.emit(snapshot)
            self._position_navigation_hud()
            self._schedule_spatial_materialization_refresh()
            self._schedule_navigation_hud_refresh()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if (
            self._manual_pan_active
            and shared_button_name(event.button()) == self._pan_button_name
        ):
            self._manual_pan_active = False
            self._pan_button_name = ""
            self.viewport().unsetCursor()
            self._commit_viewport_history("pan")
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _cycle_project_selection(self, direction: int) -> bool:
        ordered = [
            node.identity.project_id
            for node in sorted(
                self._project_nodes_by_id.values(),
                key=lambda node: (node.slot_index, node.identity.project_id),
            )
        ]
        if not ordered:
            return False
        current = self.selected_project_id()
        try:
            index = ordered.index(current)
        except ValueError:
            index = -1 if direction > 0 else 0
        target = ordered[(index + direction) % len(ordered)]
        self._select_project(target)
        item = self._items.get(target)
        if item is not None:
            item.setFocus(Qt.TabFocusReason)
        return True

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key_Space:
            self._space_pressed = True
        if event.modifiers() & Qt.AltModifier and event.key() == Qt.Key_Left:
            if self.restore_previous_viewport():
                event.accept()
                return
        if event.modifiers() & Qt.AltModifier and event.key() == Qt.Key_Right:
            if self.restore_next_viewport():
                event.accept()
                return
        if event.key() in {Qt.Key_Right, Qt.Key_Down, Qt.Key_Tab}:
            if self._cycle_project_selection(1):
                event.accept()
                return
        if event.key() in {Qt.Key_Left, Qt.Key_Up, Qt.Key_Backtab}:
            if self._cycle_project_selection(-1):
                event.accept()
                return
        if event.key() in {Qt.Key_Return, Qt.Key_Enter}:
            if self.activate_selected_project():
                event.accept()
                return
        if event.key() == Qt.Key_F:
            if self.focus_selected_project():
                event.accept()
                return
        if event.key() in {Qt.Key_Plus, Qt.Key_Equal}:
            snapshot = self._viewport_store.zoom_by(1.12)
            self._apply_viewport_snapshot(snapshot)
            self.viewport_snapshot_changed.emit(snapshot)
            self._viewport_history_timer.start()
            event.accept()
            return
        if event.key() == Qt.Key_Minus:
            snapshot = self._viewport_store.zoom_by(1.0 / 1.12)
            self._apply_viewport_snapshot(snapshot)
            self.viewport_snapshot_changed.emit(snapshot)
            self._viewport_history_timer.start()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self._closed:
            return
        self._refresh_spatial_materialization()
        if self._pending_runtime_overlays is not None:
            self._runtime_overlay_timer.start()
        if self._pending_status is not None:
            self._status_timer.start()
        self._schedule_navigation_hud_refresh()
        self._position_navigation_hud()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        for timer in (
            self._runtime_overlay_timer,
            self._status_timer,
            self._hud_refresh_timer,
            self._viewport_history_timer,
            self._materialization_timer,
        ):
            timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._closed = True
        for timer in (
            self._runtime_overlay_timer,
            self._status_timer,
            self._hud_refresh_timer,
            self._viewport_history_timer,
            self._materialization_timer,
        ):
            timer.stop()
        super().closeEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key_Space:
            self._space_pressed = False
        super().keyReleaseEvent(event)


PROJECT_INTERNAL_SEMANTIC_CANVAS_CONTRACT = (
    "editing_only_project_internal_semantic_canvas_module_focus_editor_bridge_v0_1"
)



class _SpatialTaskFlowNodeItem(QGraphicsObject):
    selected_node = Signal(str)
    edit_requested = Signal(str)

    def __init__(
        self, projection: TaskFlowPreviewNode, parent: QGraphicsItem | None = None
    ) -> None:
        super().__init__(parent)
        self._projection = projection
        self._runtime_highlighted = False
        self.setZValue(5.5)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setFlag(QGraphicsItem.ItemIsFocusable, True)
        self.setToolTip(
            f"{projection.label}\n{projection.spec_id}\n"
            "单击选择正式 Blueprint 节点；双击通过现有 Portal 编辑"
        )

    @property
    def node_id(self) -> str:
        return self._projection.node_id

    def update_projection(self, projection: TaskFlowPreviewNode) -> None:
        self._projection = projection
        self.update()

    def set_runtime_highlighted(self, highlighted: bool) -> None:
        if bool(highlighted) == self._runtime_highlighted:
            return
        self._runtime_highlighted = bool(highlighted)
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0.0, 0.0, 142.0, 66.0)

    def paint(self, painter, option, widget=None) -> None:
        del option, widget
        palette = QApplication.palette()
        rect = self.boundingRect().adjusted(1.0, 1.0, -1.0, -1.0)
        fill = QColor(palette.alternateBase().color())
        fill.setAlpha(230)
        painter.setBrush(QBrush(fill))
        pen_color = QColor("#55b7ff") if self._runtime_highlighted else QColor(palette.mid().color())
        style = Qt.SolidLine if self._projection.enabled else Qt.DashLine
        painter.setPen(_cosmetic_pen(pen_color, 2.4 if self._runtime_highlighted else 1.2, style))
        radius = 24.0 if self._projection.kind is TaskFlowPreviewNodeKind.GOAL else 14.0
        painter.drawRoundedRect(rect, radius, radius)
        font = QFont(painter.font())
        font.setBold(True)
        font.setPointSize(max(8, font.pointSize() - 1))
        painter.setFont(font)
        painter.setPen(QPen(palette.text().color()))
        kind = {
            TaskFlowPreviewNodeKind.GOAL: "GOAL",
            TaskFlowPreviewNodeKind.MODULE_REFERENCE: "MODULE",
            TaskFlowPreviewNodeKind.CAPABILITY_INVOCATION: "INVOKE",
        }[self._projection.kind]
        painter.drawText(QRectF(10.0, 7.0, 122.0, 18.0), Qt.AlignCenter, kind)
        font.setBold(False)
        painter.setFont(font)
        painter.drawText(
            QRectF(9.0, 27.0, 124.0, 30.0),
            Qt.AlignCenter | Qt.TextWordWrap,
            self._projection.label,
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.selected_node.emit(self.node_id)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.edit_requested.emit(self.node_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in {Qt.Key_Return, Qt.Key_Enter}:
            self.edit_requested.emit(self.node_id)
            event.accept()
            return
        super().keyPressEvent(event)


class _SpatialTaskFlowEdgeItem(QGraphicsLineItem):
    def __init__(
        self, projection: TaskFlowPreviewEdge, parent: QGraphicsItem | None = None
    ) -> None:
        super().__init__(parent)
        self._projection = projection
        self._runtime_highlighted = False
        self.setZValue(5.0)
        self.setAcceptedMouseButtons(Qt.NoButton)

    @property
    def edge_id(self) -> str:
        return self._projection.edge_id

    def update_projection(self, projection: TaskFlowPreviewEdge) -> None:
        self._projection = projection
        self.update()

    def set_runtime_highlighted(self, highlighted: bool) -> None:
        self._runtime_highlighted = bool(highlighted)
        self.update()

    def paint(self, painter, option, widget=None) -> None:
        del option, widget
        color = QColor("#55b7ff") if self._runtime_highlighted else QColor("#657a90")
        style = Qt.SolidLine if self._projection.enabled else Qt.DashLine
        painter.setPen(_cosmetic_pen(color, 2.2 if self._runtime_highlighted else 1.2, style))
        painter.drawLine(self.line())


class _SpatialL4NodeItem(QGraphicsObject):
    """Lightweight readonly projection of one canonical Blueprint node."""

    selected_node = Signal(str, str)
    edit_requested = Signal(str, str)

    _RECT = QRectF(0.0, 0.0, 176.0, 88.0)

    def __init__(
        self,
        module_id: str,
        projection: L4NodeProjection,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._module_id = str(module_id)
        self._projection = projection
        self._hovered = False
        self.setZValue(7.4)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setFlag(QGraphicsItem.ItemIsFocusable, True)
        self._sync_tooltip()

    @property
    def node_id(self) -> str:
        return self._projection.node_id

    def update_projection(self, projection: L4NodeProjection) -> None:
        self._projection = projection
        self._sync_tooltip()
        self.update()

    def _sync_tooltip(self) -> None:
        inputs = ", ".join(item.label for item in self._projection.input_ports[:4]) or "—"
        outputs = ", ".join(item.label for item in self._projection.output_ports[:4]) or "—"
        self.setToolTip(
            f"{self._projection.label}\n{self._projection.spec_id}\n"
            f"IN: {inputs}\nOUT: {outputs}\n"
            "单击选择正式节点；双击或 Enter 通过现有 Portal 编辑"
        )
        self.setData(0, f"L4 节点 {self._projection.label}")
        self.setData(1, (
            f"只读节点投影，{len(self._projection.input_ports)} 个输入端口，"
            f"{len(self._projection.output_ports)} 个输出端口"
        ))

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(self._RECT)

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        palette = QApplication.palette()
        rect = self.boundingRect().adjusted(1.0, 1.0, -1.0, -1.0)
        failure = self._projection.failure_count > 0
        active = self._projection.runtime_state in {"ACTIVE", "RUNNING"}
        accent = QColor("#ff5b67" if failure else "#4fd1c5" if active else "#6c8caf")
        fill = QColor(palette.alternateBase().color())
        fill.setAlpha(236 if self._hovered or self.hasFocus() else 218)
        painter.setBrush(QBrush(fill))
        painter.setPen(_cosmetic_pen(accent, 2.4 if failure or active else 1.25))
        painter.drawRoundedRect(rect, 18.0, 18.0)

        font = QFont(painter.font())
        font.setBold(True)
        font.setPointSize(max(8, font.pointSize() - 1))
        painter.setFont(font)
        painter.setPen(QPen(palette.text().color()))
        painter.drawText(
            QRectF(12.0, 8.0, 152.0, 20.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._projection.label,
        )
        font.setBold(False)
        font.setPointSize(max(7, font.pointSize() - 1))
        painter.setFont(font)
        muted = QColor(palette.text().color())
        muted.setAlpha(160)
        painter.setPen(QPen(muted))
        painter.drawText(
            QRectF(12.0, 29.0, 152.0, 18.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._projection.spec_id,
        )
        port_text = f"IN {len(self._projection.input_ports)}  ·  OUT {len(self._projection.output_ports)}"
        painter.drawText(
            QRectF(12.0, 51.0, 152.0, 18.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            port_text,
        )
        state_text = self._projection.runtime_state or self._projection.availability.value
        state_colour = QColor(accent)
        state_colour.setAlpha(220)
        painter.setPen(QPen(state_colour))
        painter.drawText(
            QRectF(12.0, 69.0, 152.0, 14.0),
            Qt.AlignRight | Qt.AlignVCenter,
            state_text,
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.selected_node.emit(self._module_id, self.node_id)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.edit_requested.emit(self._module_id, self.node_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in {Qt.Key_Return, Qt.Key_Enter}:
            self.edit_requested.emit(self._module_id, self.node_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)


class _SpatialL4EdgeItem(QGraphicsLineItem):
    """Readonly formal Blueprint edge inside the lightweight L4 projection."""

    def __init__(
        self,
        module_id: str,
        projection: L4EdgeProjection,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._module_id = str(module_id)
        self._projection = projection
        self.setZValue(7.0)
        self.setAcceptedMouseButtons(Qt.NoButton)

    @property
    def stable_id(self) -> str:
        return f"{self._module_id}:{self._projection.edge_id}"

    def update_projection(self, projection: L4EdgeProjection) -> None:
        self._projection = projection
        self.update()

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        active = self._projection.runtime_state in {"ACTIVE", "RUNNING"}
        failed = self._projection.runtime_state in {"FAILED", "INVALID", "REFUSED"}
        colour = QColor("#ff5b67" if failed else "#4fd1c5" if active else "#53677d")
        style = Qt.SolidLine if self._projection.enabled else Qt.DashLine
        painter.setPen(_cosmetic_pen(colour, 2.2 if active or failed else 1.1, style))
        painter.drawLine(self.line())


class _SpatialL4UnavailableItem(QGraphicsObject):
    """Explicit fail-closed L4 diagnostic; never synthesizes a Blueprint node."""

    def __init__(
        self,
        module_id: str,
        diagnostic_codes: tuple[str, ...],
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._module_id = str(module_id)
        self._diagnostic_codes = tuple(diagnostic_codes)
        self.setZValue(7.3)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setData(0, "L4 节点调试不可用")

    def update_diagnostics(self, diagnostic_codes: tuple[str, ...]) -> None:
        self._diagnostic_codes = tuple(diagnostic_codes)
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802
        # V4.298: unavailable L4 is a bounded diagnostic hint, never a fake
        # semantic surface or a wall across the focused module.
        return QRectF(-118.0, -22.0, 236.0, 44.0)

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        rect = self.boundingRect().adjusted(1.0, 1.0, -1.0, -1.0)
        fill = QColor("#211c25")
        fill.setAlpha(226)
        painter.setBrush(QBrush(fill))
        painter.setPen(_cosmetic_pen(QColor("#d18bd1"), 1.4, Qt.DashLine))
        painter.drawRoundedRect(rect, 20.0, 20.0)
        painter.setPen(QPen(QColor("#e7c4e7")))
        code = self._diagnostic_codes[0] if self._diagnostic_codes else "NOT_AVAILABLE"
        painter.drawText(
            rect.adjusted(12.0, 6.0, -12.0, -6.0),
            Qt.AlignCenter,
            f"L4 不可用 · {code} · 查看检查器",
        )


class _SpatialModuleClusterHullItem(QGraphicsObject):
    """Presentation-only L2 cluster hull derived from saved module geometry."""

    def __init__(
        self, sector: str, label: str, rect: QRectF, parent: QGraphicsItem | None = None
    ) -> None:
        super().__init__(parent)
        self._sector = str(sector or "other")
        self._label = str(label or self._sector)
        self._rect = QRectF(0.0, 0.0, max(1.0, rect.width()), max(1.0, rect.height()))
        self.setPos(rect.topLeft())
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsFocusable, False)
        self.setZValue(-1.0)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(self._rect)

    def update_geometry(self, rect: QRectF, label: str) -> None:
        next_rect = QRectF(0.0, 0.0, max(1.0, rect.width()), max(1.0, rect.height()))
        if next_rect != self._rect:
            self.prepareGeometryChange()
            self._rect = next_rect
        self._label = str(label or self._sector)
        self.setPos(rect.topLeft())
        self.update()

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del option, widget
        palette = QApplication.palette()
        colours = {
            "perception": QColor("#38bdf8"),
            "execution": QColor("#34d399"),
            "resource": QColor("#f59e0b"),
            "result": QColor("#a78bfa"),
            "recovery": QColor("#fb7185"),
            "other": QColor(palette.mid().color()),
        }
        colour = QColor(colours.get(self._sector, colours["other"]))
        border = QColor(colour)
        border.setAlpha(86)
        fill = QColor(colour)
        fill.setAlpha(7)
        rect = self.boundingRect().adjusted(1.0, 1.0, -1.0, -1.0)
        painter.setPen(_cosmetic_pen(border, 1.1, Qt.DashLine))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 22.0, 22.0)
        font = QFont(painter.font())
        font.setPointSize(max(7, font.pointSize() - 2))
        font.setBold(True)
        painter.setFont(font)
        label_colour = QColor(colour)
        label_colour.setAlpha(118)
        painter.setPen(QPen(label_colour))
        painter.drawText(
            QRectF(rect.left() + 12.0, rect.top() + 7.0, rect.width() - 24.0, 20.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._label,
        )


class _SpatialModuleItem(QGraphicsObject):
    selected_module = Signal(str)
    activated_module = Signal(str)
    hovered_module = Signal(str)
    position_previewed = Signal(str, float, float)
    position_commit_requested = Signal(str, float, float)
    position_cancelled = Signal(str)

    def __init__(
        self,
        projection: SpatialModuleNodeProjection,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._projection = projection
        self._module_view = projection.source_view
        self._badge = self._module_view.status_badge
        self._semantic_band = ProjectInternalZoomBand.PROJECT_INTERNALS
        self._unified_semantic_band: UnifiedSemanticZoomBand | None = None
        self._selected = False
        self._dimmed = False
        self._hovered = False
        self._runtime_entity: SpatialRuntimeEntityProjection | None = None
        self._fact_motion = _FactMotionController()
        self._local_ecology: ModuleLocalEcologyProjection | None = None
        self._live_orchestrator: LiveOrchestratorProjection | None = None
        self._drag_origin: QPointF | None = None
        self._drag_active = False
        self._projection_update_active = False
        self.setPos(projection.anchor_x, projection.anchor_y)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setFlag(QGraphicsItem.ItemIsFocusable, True)
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self._set_authoritative_tooltip(
            f"{self._module_view.label}\n双击或按 Enter 进入模块详情"
        )

    def _set_authoritative_tooltip(self, text: str) -> None:
        """Update tooltip facts without bypassing semantic interaction admission."""

        tooltip = str(text or "")
        self._spatial_admission_tooltip = tooltip
        if not getattr(self, "_spatial_admission_defaults_remembered", False):
            self.setToolTip(tooltip)
            return
        self.setToolTip(
            tooltip if getattr(self, "_semantic_tooltip_enabled", False) else ""
        )

    @property
    def module_id(self) -> str:
        return self._module_view.identity.module_id

    @property
    def visual_entity_id(self) -> str:
        return self._projection.visual_entity_id

    @property
    def runtime_entity(self) -> SpatialRuntimeEntityProjection | None:
        return self._runtime_entity

    @property
    def visual_role(self) -> StructuralVisualRole:
        return self._projection.visual_role

    @property
    def drag_handle_visible(self) -> bool:
        return bool(self.flags() & QGraphicsItem.ItemIsMovable) and (
            self._selected or self._hovered or self.hasFocus()
        )

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt override
        return QRectF(0.0, 0.0, self._projection.width, self._projection.height)

    def shape(self) -> QPainterPath:  # noqa: N802 - Qt override
        return _living_cell_role_path(
            self.boundingRect().adjusted(3.0, 3.0, -3.0, -3.0),
            self._projection.visual_role,
        )

    def update_projection(self, projection: SpatialModuleNodeProjection) -> None:
        geometry_changed = (
            projection.width != self._projection.width
            or projection.height != self._projection.height
        )
        if geometry_changed:
            self.prepareGeometryChange()
        self._projection = projection
        self._module_view = projection.source_view
        self._set_authoritative_tooltip(
            f"{self._module_view.label}\n{projection.visual_role.value} · "
            "双击或按 Enter 进入模块详情"
        )
        self._projection_update_active = True
        try:
            self.setPos(projection.anchor_x, projection.anchor_y)
        finally:
            self._projection_update_active = False
        self.update()

    def set_layout_authoring_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if not enabled and self._drag_active:
            origin = QPointF(self._drag_origin or self.pos())
            self._projection_update_active = True
            try:
                self.setPos(origin)
            finally:
                self._projection_update_active = False
            self._drag_active = False
            self._drag_origin = None
            self.position_cancelled.emit(self.module_id)
        self.setFlag(QGraphicsItem.ItemIsMovable, enabled)
        self.setCursor(QCursor(Qt.OpenHandCursor if enabled else Qt.ArrowCursor))
        self.update()

    def set_transient_position(self, x: float, y: float) -> None:
        target = QPointF(float(x), float(y))
        if self.pos() == target:
            return
        self._projection_update_active = True
        try:
            self.setPos(target)
        finally:
            self._projection_update_active = False

    def set_status_badge(self, badge: ReadonlyStatusBadge) -> None:
        if badge == self._badge:
            return
        self._badge = badge
        self.update()

    @property
    def fact_motion_active(self) -> bool:
        return self._fact_motion.active

    def set_fact_motion_context(
        self, *, reduced_motion: bool, selected_run_visible: bool
    ) -> None:
        self._fact_motion.set_enabled(
            motion_allowed(
                self._fact_motion.projection,
                reduced_motion=bool(reduced_motion),
                selected_run_visible=bool(selected_run_visible),
            )
        )
        self.update()

    def advance_fact_motion(self) -> bool:
        changed = self._fact_motion.advance()
        if changed:
            self.update()
        return changed

    def set_runtime_entity(self, entity: SpatialRuntimeEntityProjection | None) -> None:
        if entity == self._runtime_entity:
            return
        self._runtime_entity = entity
        self._fact_motion.set_runtime_entity(entity)
        if entity is not None:
            self._set_authoritative_tooltip(
                f"{self._module_view.label}\n{self._projection.visual_role.value}\n"
                f"{entity.label} · {entity.visual_state.value}\n"
                f"{entity.detail}\nsource={entity.source_kind}:{entity.source_identity}"
            )
        else:
            self._set_authoritative_tooltip(
                f"{self._module_view.label}\n{self._projection.visual_role.value} · "
                "双击或按 Enter 进入模块详情"
            )
        self.update()

    def set_local_ecology(
        self, projection: ModuleLocalEcologyProjection | None
    ) -> None:
        if projection == self._local_ecology:
            return
        self._local_ecology = projection
        self.update()

    def set_live_orchestrator(
        self, projection: LiveOrchestratorProjection | None
    ) -> None:
        if projection == self._live_orchestrator:
            return
        self._live_orchestrator = projection
        self.update()

    def set_semantic_band(self, band: ProjectInternalZoomBand) -> None:
        if band is self._semantic_band:
            return
        self._semantic_band = band
        self.update()

    def set_unified_semantic_band(
        self, band: UnifiedSemanticZoomBand | None
    ) -> None:
        if band is self._unified_semantic_band:
            return
        self._unified_semantic_band = band
        self.update()

    def set_visual_selection(self, selected: bool, dimmed: bool) -> None:
        if selected == self._selected and dimmed == self._dimmed:
            return
        self._selected = bool(selected)
        self._dimmed = bool(dimmed)
        # Module items own the L3 ecology only. L4 nodes are structural-content
        # siblings, but the visual shell still must never be dimmed through parent
        # opacity because its L3 descendants would inherit that opacity.
        self.update()

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del widget
        screen_lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(
            painter.worldTransform()
        )
        palette = QApplication.palette()
        rect = self.boundingRect().adjusted(5.0, 5.0, -5.0, -5.0)
        role = self._projection.visual_role
        is_orchestrator = role is StructuralVisualRole.ORCHESTRATOR_NUCLEUS
        display_detail = str(
            getattr(self, "_semantic_detail_level", "module_internals")
        )
        if display_detail == "node_context_shell":
            # At L4 the Blueprint node plane owns the visual subject.  Preserve
            # only a bounded identity marker at the module's saved anchor; never
            # repaint the complete fixed-size cell shell behind the nodes.
            marker_width = min(190.0, max(96.0, rect.width() - 20.0))
            marker_rect = QRectF(
                rect.center().x() - marker_width * 0.5,
                rect.top() + 8.0,
                marker_width,
                38.0,
            )
            accent = QColor(semantic_token_for_role(role).accent_hex)
            fill = QColor(palette.alternateBase().color())
            fill.setAlpha(196)
            border = QColor(accent)
            border.setAlpha(150)
            painter.setBrush(QBrush(fill))
            painter.setPen(_cosmetic_pen(border, 1.2))
            painter.drawRoundedRect(marker_rect, 16.0, 16.0)
            _draw_role_glyph(
                painter,
                role,
                QRectF(marker_rect.left() + 10.0, marker_rect.top() + 8.0, 22.0, 22.0),
            )
            font = QFont(painter.font())
            font.setBold(True)
            font.setPointSize(max(8, font.pointSize() - 1))
            painter.setFont(font)
            painter.setPen(QPen(palette.text().color()))
            label_rect = marker_rect.adjusted(40.0, 0.0, -10.0, 0.0)
            painter.drawText(
                label_rect,
                Qt.AlignLeft | Qt.AlignVCenter,
                painter.fontMetrics().elidedText(
                    self._module_view.label,
                    Qt.ElideRight,
                    max(24, int(label_rect.width())),
                ),
            )
            return
        painter.save()
        painter.setOpacity(0.68 if self._dimmed else 1.0)
        _draw_living_cell_surface(
            painter,
            rect,
            role,
            selected=self._selected,
            focused=self.hasFocus(),
        )
        painter.restore()
        if self._runtime_entity is not None:
            runtime_color = _runtime_color(
                self._runtime_entity.channel,
                self._runtime_entity.state,
            )
            painter.setBrush(Qt.NoBrush)
            painter.setPen(
                _cosmetic_pen(
                    runtime_color,
                    3.2 if self._runtime_entity.state is SpatialRuntimeState.ACTIVE else 2.6,
                )
            )
            painter.drawPath(
                _living_cell_role_path(
                    rect.adjusted(6.0, 6.0, -6.0, -6.0),
                    role,
                )
            )
            _draw_fact_motion_overlay(
                painter,
                rect,
                role,
                color=runtime_color,
                controller=self._fact_motion,
            )

        if display_detail == "project_summary_marker":
            # L1 renders this very same module item at its authoritative position,
            # with a reduced internal paint recipe and no interaction authority.
            if screen_lod >= 0.24:
                glyph_rect = QRectF(
                    rect.center().x() - 12.0,
                    rect.center().y() - 18.0,
                    24.0,
                    22.0,
                )
                _draw_role_glyph(painter, role, glyph_rect)
            if screen_lod >= 0.42:
                marker_font = QFont(painter.font())
                marker_font.setBold(True)
                marker_font.setPointSize(max(8, marker_font.pointSize() - 1))
                painter.setFont(marker_font)
                painter.setPen(QPen(palette.text().color()))
                label_rect = QRectF(
                    16.0,
                    rect.center().y() + 7.0,
                    rect.width() - 32.0,
                    24.0,
                )
                painter.drawText(
                    label_rect,
                    Qt.AlignCenter,
                    painter.fontMetrics().elidedText(
                        self._module_view.label,
                        Qt.ElideRight,
                        max(24, int(label_rect.width())),
                    ),
                )
            return

        title_font = QFont(painter.font())
        title_font.setBold(True)
        title_font.setPointSize(max(13 if is_orchestrator else 10, title_font.pointSize() + (4 if is_orchestrator else 1)))
        painter.setFont(title_font)
        painter.setPen(QPen(palette.text().color()))
        if screen_lod < 0.38:
            return
        glyph_rect = QRectF(18.0, 19.0, 24.0, 22.0)
        _draw_role_glyph(painter, role, glyph_rect)
        module_title_rect = QRectF(
            18.0 if is_orchestrator else 48.0,
            14.0,
            rect.width() - (36.0 if is_orchestrator else 66.0),
            34.0,
        )
        module_title = painter.fontMetrics().elidedText(
            self._module_view.label,
            Qt.ElideRight,
            max(24, int(module_title_rect.width())),
        )
        painter.drawText(
            module_title_rect,
            Qt.AlignCenter if is_orchestrator else Qt.AlignLeft | Qt.AlignVCenter,
            module_title,
        )

        if display_detail in {"supporting_shell", "node_context_shell"}:
            # Supporting modules preserve location and identity only.  They must
            # not reproduce the full L2 card body, status, tooltip or commands
            # while another module/L4 node set owns interaction authority.
            return

        if not is_orchestrator:
            badge_rect = QRectF(rect.right() - 96.0, 12.0, 78.0, 26.0)
            painter.setPen(QPen(palette.mid().color()))
            painter.setBrush(QBrush(palette.alternateBase().color()))
            painter.drawRoundedRect(badge_rect, 9.0, 9.0)
            badge_font = QFont(painter.font())
            badge_font.setPointSize(max(7, badge_font.pointSize() - 2))
            badge_font.setBold(False)
            painter.setFont(badge_font)
            painter.drawText(badge_rect, Qt.AlignCenter, self._badge.label or self._badge.status)

        detail_font = QFont(painter.font())
        detail_font.setPointSize(max(8, detail_font.pointSize() - (0 if is_orchestrator else 1)))
        detail_font.setBold(False)
        painter.setFont(detail_font)
        painter.setPen(QPen(palette.text().color()))
        module_focus = display_detail == "module_focus"
        if not module_focus:
            if is_orchestrator and self._live_orchestrator is not None:
                goal = self._live_orchestrator.fact(OrchestratorFactKind.ACTIVE_GOAL)
                intent = self._live_orchestrator.fact(OrchestratorFactKind.INTENT_DISPATCH)
                controller = self._live_orchestrator.fact(OrchestratorFactKind.CONTROLLER)
                feedback = self._live_orchestrator.fact(OrchestratorFactKind.FEEDBACK)
                def _row(fact):
                    return (fact.identity or fact.label) if fact is not None else "NOT_AVAILABLE"
                detail = (
                    f"Goal: {_row(goal)}\n"
                    f"Intent: {_row(intent)}\n"
                    f"Controller: {_row(controller)}\n"
                    f"Feedback: {feedback.label if feedback is not None else 'NOT_AVAILABLE'}"
                )
            else:
                detail = (
                    "Goal / Intent / Controller / Feedback · NOT_AVAILABLE"
                    if is_orchestrator
                    else f"{self._projection.sector} · {self._module_view.editor_label}"
                )
        else:
            ecology = self._local_ecology
            if ecology is None:
                detail = (
                    f"{self._module_view.description}\n"
                    f"目标：{self._module_view.editor_label}\n"
                    "局部生态：NOT_AVAILABLE"
                )
            else:
                detail = (
                    f"I/O {len(ecology.input_ports)}/{len(ecology.output_ports)} · "
                    f"资源 {len(ecology.references)}\n"
                    f"局部运行 {len(ecology.runtime_entities)} 节点 / "
                    f"{len(ecology.trace_highlights)} 轨迹\n"
                    f"结果：{ecology.result_label}"
                )
                if ecology.diagnostic_codes:
                    detail += "\n降级：" + " · ".join(ecology.diagnostic_codes[:2])
        if self._runtime_entity is not None:
            detail = (
                f"{detail}\n{self._runtime_entity.channel.value}: "
                f"{self._runtime_entity.visual_state.value}"
            )
            painter.setPen(
                QPen(
                    _runtime_color(
                        self._runtime_entity.channel,
                        self._runtime_entity.state,
                    )
                )
            )
        painter.drawText(
            QRectF(18.0, 58.0, rect.width() - 36.0, rect.height() - 72.0),
            Qt.AlignCenter if is_orchestrator else Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
            detail,
        )
        if self.drag_handle_visible:
            _draw_drag_grip(painter, rect, role)

    def itemChange(self, change, value):  # noqa: N802 - Qt override
        result = super().itemChange(change, value)
        if (
            change == QGraphicsItem.ItemPositionHasChanged
            and self._drag_active
            and not self._projection_update_active
        ):
            point = self.pos()
            self.position_previewed.emit(self.module_id, point.x(), point.y())
        return result

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.selected_module.emit(self.module_id)
            if bool(self.flags() & QGraphicsItem.ItemIsMovable):
                self._drag_origin = QPointF(self.pos())
                self._drag_active = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().mouseReleaseEvent(event)
        if event.button() != Qt.LeftButton or not self._drag_active:
            return
        origin = QPointF(self._drag_origin or self.pos())
        current = QPointF(self.pos())
        self._drag_active = False
        self._drag_origin = None
        if (current - origin).manhattanLength() <= 1e-9:
            self.position_cancelled.emit(self.module_id)
            return
        self.position_commit_requested.emit(self.module_id, current.x(), current.y())

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key_Escape and self._drag_active:
            origin = QPointF(self._drag_origin or self.pos())
            self._projection_update_active = True
            try:
                self.setPos(origin)
            finally:
                self._projection_update_active = False
            self._drag_active = False
            self._drag_origin = None
            self.ungrabMouse()
            self.position_cancelled.emit(self.module_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            self.activated_module.emit(self.module_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.update()
        super().focusOutEvent(event)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._hovered = True
        self.update()
        self.hovered_module.emit(self.module_id)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._hovered = False
        self.update()
        self.hovered_module.emit("")
        super().hoverLeaveEvent(event)


class _SpatialModulePortalHitTarget(QGraphicsObject):
    """Dedicated hit target for the compact L3 Portal affordance.

    The affordance is painted by its owning ecology item, but it needs its own
    child hit surface so mouse delivery cannot be stolen by the large formal
    module shell underneath it.  This object owns no navigation or Blueprint
    state; it emits one local activation signal only.
    """

    activated = Signal()

    def __init__(self, rect: QRectF, parent: QGraphicsItem) -> None:
        super().__init__(parent)
        self._rect = QRectF(0.0, 0.0, rect.width(), rect.height())
        self.setPos(rect.topLeft())
        self.setZValue(20.0)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setAcceptHoverEvents(True)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip("显式编辑当前模块的精确 Blueprint；不会代替大地图 L4")

    def set_interactive(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self.setAcceptedMouseButtons(Qt.LeftButton if enabled else Qt.NoButton)
        self.setAcceptHoverEvents(enabled)
        self.setEnabled(enabled)
        self.setToolTip(
            "显式编辑当前模块的精确 Blueprint；不会代替大地图 L4"
            if enabled
            else ""
        )

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt override
        return QRectF(self._rect)

    def shape(self) -> QPainterPath:  # noqa: N802 - Qt override
        path = QPainterPath()
        path.addRoundedRect(self.boundingRect(), 16.0, 16.0)
        return path

    def paint(self, painter, option, widget=None) -> None:  # noqa: N802
        del painter, option, widget

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            self.activated.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            # The first press in Qt's double-click sequence already emitted the
            # activation.  Accept the double-click itself without publishing a
            # duplicate Portal request.
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _SpatialModuleLocalEcologyItem(QGraphicsObject):
    """Compact scene-native readonly L3 ecology anchored to one formal module identity.

    This renderer consumes the existing ModuleLocalEcologyProjection unchanged.  Its
    local cells are ephemeral presentation facts: they never dirty Workspace state,
    never become Blueprint/RuntimePlan nodes, and disappear when L3 focus is left.
    """

    local_fact_selected = Signal(str, str)
    portal_requested = Signal(str)

    # L3 is a bounded work-surface summary, not a radial mini-world.  The exact
    # Blueprint remains in the existing Portal and L4 remains a readonly node
    # projection.  Keeping this envelope compact prevents the focused module from
    # consuming several times the project-space area before authoring even starts.
    _BOUNDS = QRectF(-260.0, -154.0, 520.0, 308.0)
    _CELL_WIDTH = 150.0
    _CELL_HEIGHT = 38.0
    _PORTAL_RECT = QRectF(78.0, -140.0, 168.0, 32.0)

    def __init__(
        self,
        projection: ModuleLocalEcologyProjection,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._projection = projection
        self._layout_revision = 0
        self._cells: list[dict[str, object]] = []
        self._selected_local_identity = ""
        self._hovered_local_identity = ""
        self._supporting_context = False
        self.setZValue(2.8)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setAcceptHoverEvents(True)
        self.setFlag(QGraphicsItem.ItemIsFocusable, True)
        self.setToolTip("")
        self._portal_hit_target = _SpatialModulePortalHitTarget(
            self._PORTAL_RECT,
            self,
        )
        self._portal_hit_target.activated.connect(
            lambda: self.portal_requested.emit(self.module_id)
        )
        self._rebuild_cells()

    @property
    def module_id(self) -> str:
        return self._projection.module_id

    @property
    def local_item_count(self) -> int:
        return len(self._cells)

    @property
    def layout_revision(self) -> int:
        return self._layout_revision

    @property
    def selected_local_identity(self) -> str:
        return self._selected_local_identity

    def local_fact_snapshot(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {
                "group": str(cell["group"]),
                "label": str(cell["label"]),
                "source_identity": str(cell["source_identity"]),
                "selection_kind": str(cell["selection_kind"]),
                "selection_id": str(cell["selection_id"]),
                "availability": str(cell["availability"]),
            }
            for cell in self._cells
        )

    def set_supporting_context(self, supporting: bool) -> None:
        supporting = bool(supporting)
        if supporting == self._supporting_context:
            return
        self._supporting_context = supporting
        self.setAcceptedMouseButtons(Qt.NoButton if supporting else Qt.LeftButton)
        self.setAcceptHoverEvents(not supporting)
        self.setFlag(QGraphicsItem.ItemIsFocusable, not supporting)
        self._portal_hit_target.set_interactive(not supporting)
        # L4 keeps the L3 ecology as non-interactive context, but 0.30 became
        # unreadable on dark palettes and high-DPI displays.  This is a local item
        # opacity (not a structural parent), so a modest readable floor is safe.
        self.setOpacity(0.42 if supporting else 1.0)
        self.update()

    def update_projection(self, projection: ModuleLocalEcologyProjection) -> None:
        if projection == self._projection:
            return
        self.prepareGeometryChange()
        self._projection = projection
        self._rebuild_cells()
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt override
        return QRectF(self._BOUNDS)

    def shape(self) -> QPainterPath:  # noqa: N802 - Qt override
        path = QPainterPath()
        path.addRoundedRect(self.boundingRect(), 24.0, 24.0)
        path.addRoundedRect(QRectF(self._PORTAL_RECT), 16.0, 16.0)
        for cell in self._cells:
            path.addRoundedRect(QRectF(cell["rect"]), 16.0, 16.0)
        return path

    def _append_group(
        self,
        *,
        group: str,
        origin: QPointF,
        rows: list[tuple[str, str, str, str, str]],
        availability: str,
        vertical: bool = True,
        maximum: int = 4,
    ) -> None:
        bounded = rows[:maximum]
        if not bounded:
            bounded = [("NOT_AVAILABLE", self.module_id, "module", self.module_id, "NOT_AVAILABLE")]
        for index, (label, source_identity, selection_kind, selection_id, row_availability) in enumerate(bounded):
            dx = 0.0 if vertical else float(index) * (self._CELL_WIDTH + 12.0)
            dy = float(index) * (self._CELL_HEIGHT + 10.0) if vertical else 0.0
            rect = QRectF(
                origin.x() + dx,
                origin.y() + dy,
                self._CELL_WIDTH,
                self._CELL_HEIGHT,
            )
            self._cells.append(
                {
                    "group": group,
                    "label": label,
                    "source_identity": source_identity,
                    "selection_kind": selection_kind,
                    "selection_id": selection_id,
                    "availability": row_availability or availability,
                    "rect": rect,
                }
            )

    def _rebuild_cells(self) -> None:
        selected = self._selected_local_identity
        self._cells = []
        projection = self._projection
        input_rows = [
            (
                f"IN · {item.label}",
                f"{item.source_node_id}:{item.port_id}",
                "module",
                projection.module_id,
                projection.port_availability.value,
            )
            for item in projection.input_ports
        ]
        output_rows = [
            (
                f"OUT · {item.label}",
                f"{item.source_node_id}:{item.port_id}",
                "module",
                projection.module_id,
                projection.port_availability.value,
            )
            for item in projection.output_ports
        ]
        reference_rows = [
            (
                f"{item.reference_kind} · {item.label}",
                item.source_identity or item.reference_id,
                "module",
                projection.module_id,
                item.availability.value,
            )
            for item in projection.references
        ]
        entity_rows = [
            (
                f"{item.channel.value} · {item.label}",
                item.source_identity,
                "entity",
                item.visual_entity_id,
                item.visual_state.value,
            )
            for item in projection.runtime_entities
        ]
        path_rows = [
            (
                f"{item.channel.value} · {item.label}",
                item.source_identity,
                "path",
                item.path_id,
                item.visual_state.value,
            )
            for item in projection.runtime_paths
        ]
        evidence_rows = [
            (
                f"Evidence · {item.label}",
                item.source_identity,
                "module",
                projection.module_id,
                item.state,
            )
            for item in projection.evidence
        ]
        result_rows = [
            (
                f"Result · {projection.result_label}",
                projection.run_id or projection.module_id,
                "module",
                projection.module_id,
                "AVAILABLE" if projection.run_id else "NOT_AVAILABLE",
            )
        ]
        diagnostic_rows = [
            (
                f"Gap · {code}",
                code,
                "module",
                projection.module_id,
                "NOT_AVAILABLE",
            )
            for code in projection.diagnostic_codes
        ]

        self._append_group(
            group="input_upstream",
            origin=QPointF(-244.0, -76.0),
            rows=input_rows,
            availability=projection.port_availability.value,
            maximum=2,
        )
        self._append_group(
            group="output_downstream",
            origin=QPointF(94.0, -76.0),
            rows=output_rows,
            availability=projection.port_availability.value,
            maximum=2,
        )
        self._append_group(
            group="config_resource",
            origin=QPointF(94.0, 34.0),
            rows=reference_rows,
            availability=projection.reference_availability.value,
            maximum=2,
        )
        self._append_group(
            group="mapped_runtime",
            origin=QPointF(-244.0, 34.0),
            rows=(entity_rows + path_rows),
            availability="AVAILABLE" if projection.runtime_available else "NOT_AVAILABLE",
            maximum=2,
        )
        self._append_group(
            group="evidence_result_failure",
            origin=QPointF(-75.0, 98.0),
            rows=(evidence_rows + result_rows + diagnostic_rows),
            availability="PARTIAL" if projection.diagnostic_codes else "AVAILABLE",
            vertical=False,
            maximum=2,
        )
        self._layout_revision += 1
        identities = {str(cell["source_identity"]) for cell in self._cells}
        if selected not in identities:
            self._selected_local_identity = ""

    @staticmethod
    def _group_color(group: str) -> QColor:
        return {
            "input_upstream": QColor("#5d9bd6"),
            "output_downstream": QColor("#5bc8a7"),
            "config_resource": QColor("#d4ae5f"),
            "mapped_runtime": QColor("#8b77d8"),
            "evidence_result_failure": QColor("#d77a64"),
        }.get(group, QColor("#8295a8"))

    def _cell_at(self, point: QPointF) -> dict[str, object] | None:
        for cell in reversed(self._cells):
            if QRectF(cell["rect"]).contains(point):
                return cell
        return None

    def _emit_cell(self, cell: dict[str, object] | None) -> None:
        if cell is None:
            return
        self._selected_local_identity = str(cell["source_identity"])
        self.local_fact_selected.emit(
            str(cell["selection_kind"]),
            str(cell["selection_id"]),
        )
        self.update()

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        del option, widget
        palette = QApplication.palette()
        panel = self.boundingRect().adjusted(1.0, 1.0, -1.0, -1.0)
        panel_fill = QColor(palette.base().color())
        panel_fill.setAlpha(224)
        painter.setPen(_cosmetic_pen(QColor(105, 136, 164, 92), 1.2))
        painter.setBrush(QBrush(panel_fill))
        painter.drawRoundedRect(panel, 24.0, 24.0)

        # One bounded authoring affordance replaces the previous radial centre-to-
        # cell curves.  It opens the exact existing editor; it is not a Blueprint
        # node and never changes the formal module geometry.
        portal_rect = QRectF(self._PORTAL_RECT)
        portal_fill = QColor("#20384a")
        portal_fill.setAlpha(236)
        painter.setBrush(QBrush(portal_fill))
        painter.setPen(_cosmetic_pen(QColor("#5fb3d9"), 1.4))
        painter.drawRoundedRect(portal_rect, 16.0, 16.0)
        portal_font = QFont(painter.font())
        portal_font.setPointSize(max(8, portal_font.pointSize() - 1))
        portal_font.setBold(True)
        painter.setFont(portal_font)
        painter.setPen(QPen(QColor("#d6f1ff")))
        portal_label = (
            "编辑蓝图"
            if self._projection.editor_target == "blueprint"
            else "打开模块面板"
        )
        painter.drawText(portal_rect, Qt.AlignCenter, portal_label)

        group_labels: dict[str, QRectF] = {}
        for cell in self._cells:
            group = str(cell["group"])
            rect = QRectF(cell["rect"])
            group_labels.setdefault(group, QRectF(rect))
            group_labels[group] = group_labels[group].united(rect)
            colour = self._group_color(group)
            availability = str(cell["availability"])
            selected = str(cell["source_identity"]) == self._selected_local_identity
            hovered = str(cell["source_identity"]) == self._hovered_local_identity
            fill = QColor(palette.base().color())
            fill.setAlpha(232 if "NOT_AVAILABLE" not in availability else 176)
            painter.setBrush(QBrush(fill))
            outline = QColor(colour)
            outline.setAlpha(230 if (selected or hovered) else 150)
            painter.setPen(_cosmetic_pen(outline, 2.6 if selected else (2.0 if hovered else 1.35), Qt.DashLine if "NOT_AVAILABLE" in availability else Qt.SolidLine))
            cell_path = QPainterPath()
            cell_path.addRoundedRect(rect, 18.0, 18.0)
            painter.drawPath(cell_path)

            dot = QRectF(rect.left() + 10.0, rect.center().y() - 4.0, 8.0, 8.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(colour))
            painter.drawEllipse(dot)
            font = QFont(painter.font())
            font.setPointSize(max(8, font.pointSize() - 1))
            font.setBold(selected)
            painter.setFont(font)
            painter.setPen(QPen(palette.text().color()))
            label = painter.fontMetrics().elidedText(
                str(cell["label"]), Qt.ElideRight, int(rect.width() - 32.0)
            )
            painter.drawText(rect.adjusted(24.0, 0.0, -8.0, 0.0), Qt.AlignLeft | Qt.AlignVCenter, label)

        labels = {
            "input_upstream": "INPUT / UPSTREAM",
            "output_downstream": "OUTPUT / DOWNSTREAM",
            "config_resource": "CONFIG / RESOURCE",
            "mapped_runtime": "MAPPED RUNTIME",
            "evidence_result_failure": "EVIDENCE / RESULT / FAILURE",
        }
        group_font = QFont(painter.font())
        group_font.setPointSize(max(7, group_font.pointSize() - 2))
        group_font.setBold(True)
        painter.setFont(group_font)
        for group, bounds in group_labels.items():
            colour = self._group_color(group)
            colour.setAlpha(184)
            painter.setPen(QPen(colour))
            painter.drawText(
                QRectF(bounds.left(), bounds.top() - 22.0, bounds.width(), 18.0),
                Qt.AlignLeft | Qt.AlignVCenter,
                labels.get(group, group.upper()),
            )

        status = (
            f"L3 · {self._projection.module_label} · "
            f"run {self._projection.run_id[:10]}"
            if self._projection.run_id
            else f"L3 · {self._projection.module_label} · RUNTIME NOT_AVAILABLE"
        )
        status_font = QFont(painter.font())
        status_font.setPointSize(max(8, status_font.pointSize()))
        status_font.setBold(True)
        painter.setFont(status_font)
        painter.setPen(QPen(QColor("#8fa9c2")))
        painter.drawText(QRectF(-244.0, -140.0, 300.0, 28.0), Qt.AlignLeft | Qt.AlignVCenter, status)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            if self._PORTAL_RECT.contains(event.pos()):
                self.portal_requested.emit(self.module_id)
                event.accept()
                return
            cell = self._cell_at(event.pos())
            if cell is not None:
                self._emit_cell(cell)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.LeftButton:
            cell = self._cell_at(event.pos())
            if cell is not None:
                self._emit_cell(cell)
            self.portal_requested.emit(self.module_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def hoverMoveEvent(self, event) -> None:  # noqa: N802 - Qt override
        cell = self._cell_at(event.pos())
        identity = str(cell["source_identity"]) if cell is not None else ""
        if identity != self._hovered_local_identity:
            self._hovered_local_identity = identity
            if cell is not None:
                self.setToolTip(
                    f"{cell['label']}\nsource={cell['source_identity']}\n"
                    f"availability={cell['availability']}"
                )
            else:
                self.setToolTip("")
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._hovered_local_identity = ""
        self.setToolTip("")
        self.update()
        super().hoverLeaveEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        if not self._cells:
            super().keyPressEvent(event)
            return
        if event.key() in {Qt.Key_Left, Qt.Key_Up, Qt.Key_Backtab}:
            direction = -1
        elif event.key() in {Qt.Key_Right, Qt.Key_Down, Qt.Key_Tab}:
            direction = 1
        else:
            direction = 0
        identities = [str(cell["source_identity"]) for cell in self._cells]
        if direction:
            try:
                index = identities.index(self._selected_local_identity)
            except ValueError:
                index = -1 if direction > 0 else 0
            self._selected_local_identity = identities[(index + direction) % len(identities)]
            self.update()
            event.accept()
            return
        if event.key() in {Qt.Key_Return, Qt.Key_Enter}:
            if (
                not self._selected_local_identity
                or event.modifiers() & (Qt.ControlModifier | Qt.MetaModifier)
            ):
                self.portal_requested.emit(self.module_id)
            else:
                try:
                    index = identities.index(self._selected_local_identity)
                except ValueError:
                    index = 0
                self._emit_cell(self._cells[index])
            event.accept()
            return
        super().keyPressEvent(event)


class ProjectInternalSemanticCanvas(QGraphicsView):
    """Project-internal renderer; explicit enter actions alone mutate the formal route."""

    module_selected = Signal(str)
    module_activated = Signal(str)
    module_editor_requested = Signal(str)
    module_position_commit_requested = Signal(str, float, float)
    presentation_project_owner_changed = Signal(str)
    presentation_module_owner_changed = Signal(str, str)
    runtime_fact_selected = Signal(str, str)
    viewport_snapshot_changed = Signal(object)
    interaction_snapshot_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ProjectInternalSemanticCanvas")
        self.setAccessibleName("项目内部模块空间画布")
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.setViewportUpdateMode(QGraphicsView.MinimalViewportUpdate)
        self.setCacheMode(QGraphicsView.CacheBackground)
        self.setOptimizationFlag(QGraphicsView.DontSavePainterState, True)
        self.setOptimizationFlag(QGraphicsView.DontAdjustForAntialiasing, True)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().installEventFilter(self)
        self._viewport_store = SpatialInternalViewportStore()
        self._interaction_store = SpatialInteractionStore()
        self._projection: ProjectInternalSceneProjection | None = None
        self._transient_projection: ProjectInternalSceneProjection | None = None
        self._layout_authoring_enabled = True
        self._items: dict[str, _SpatialModuleItem] = {}
        self._relation_items: dict[str, _SpatialEditingRelationLineItem] = {}
        self._runtime_path_items: dict[str, _SpatialRuntimeLineItem] = {}
        self._diagnostic_path_items: dict[str, _SpatialDiagnosticPathLineItem] = {}
        self._runtime_overlay: SpatialRuntimeOverlaySnapshot | None = None
        self._failure_drilldown: FailureEvidenceDrilldownSnapshot | None = None
        self._pending_runtime_overlay: SpatialRuntimeOverlaySnapshot | None = None
        self.input_profile = get_preset("automation_default")
        self._space_pressed = False
        self._display_preferences = SpatialDisplayPreferences()
        self._runtime_overlay_timer = QTimer(self)
        self._runtime_overlay_timer.setSingleShot(True)
        self._runtime_overlay_timer.setInterval(self._display_preferences.overlay_coalesce_ms)
        self._runtime_overlay_timer.timeout.connect(self._apply_pending_runtime_overlay)
        self._runtime_animation_timer = QTimer(self)
        self._runtime_animation_timer.setInterval(
            self._display_preferences.runtime_animation_interval_ms
        )
        self._runtime_animation_timer.timeout.connect(self._advance_runtime_paths)
        self._pending_status: SpatialModuleStatusOverlaySnapshot | None = None
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(self._display_preferences.status_coalesce_ms)
        self._status_timer.timeout.connect(self._apply_pending_status)
        self._hud_refresh_timer = QTimer(self)
        self._hud_refresh_timer.setSingleShot(True)
        self._hud_refresh_timer.setInterval(self._display_preferences.hud_refresh_coalesce_ms)
        self._hud_refresh_timer.timeout.connect(self._refresh_navigation_hud)
        self._manual_pan_active = False
        self._pan_button_name = ""
        self._last_pan_pos = QPoint()
        self._viewport_history = SpatialViewportHistoryStore(capacity=32)
        self._viewport_history_timer = QTimer(self)
        self._viewport_history_timer.setSingleShot(True)
        self._viewport_history_timer.setInterval(650)
        self._wheel_anchor_view: QPoint | None = None
        self._wheel_anchor_scene: QPointF | None = None
        self._viewport_history_timer.timeout.connect(self._finish_wheel_zoom_gesture)
        self._history_scope_id = ""
        self._navigation_hud = SpatialNavigationHud(self.viewport())
        self._navigation_hud.history_back_requested.connect(self.restore_previous_viewport)
        self._navigation_hud.history_forward_requested.connect(self.restore_next_viewport)
        self._navigation_hud.camera_center_requested.connect(self._center_from_minimap)
        self._apply_viewport_snapshot(self._viewport_store.snapshot())
        self._position_navigation_hud()

    @property
    def viewport_snapshot(self) -> SpatialInternalViewportSnapshot:
        return self._viewport_store.snapshot()

    @property
    def interaction_snapshot(self):
        return self._interaction_store.snapshot()

    @property
    def scene_projection(self) -> ProjectInternalSceneProjection | None:
        return self._projection

    @property
    def display_scene_projection(self) -> ProjectInternalSceneProjection | None:
        return self._transient_projection or self._projection

    @property
    def viewport_history_snapshot(self):
        return self._viewport_history.snapshot()

    @property
    def minimap_snapshot(self):
        return self._navigation_hud.minimap.snapshot

    @property
    def module_item_count(self) -> int:
        return len(self._items)

    def set_input_profile(self, profile: CanvasInputProfile) -> None:
        self.input_profile = profile
        self.setToolTip(f"画布平移：{profile.label}")

    def set_layout_authoring_enabled(self, enabled: bool) -> None:
        self._layout_authoring_enabled = bool(enabled)
        for item in self._items.values():
            item.set_layout_authoring_enabled(self._layout_authoring_enabled)
        if not self._layout_authoring_enabled:
            self.cancel_module_layout_preview()

    def set_spatial_display_preferences(
        self, preferences: SpatialDisplayPreferences
    ) -> None:
        self._display_preferences = preferences.normalized()
        self._runtime_overlay_timer.setInterval(
            self._display_preferences.overlay_coalesce_ms
        )
        self._status_timer.setInterval(self._display_preferences.status_coalesce_ms)
        self._hud_refresh_timer.setInterval(
            self._display_preferences.hud_refresh_coalesce_ms
        )
        self._runtime_animation_timer.setInterval(
            self._display_preferences.runtime_animation_interval_ms
        )
        self._rebuild_runtime_paths()
        self.viewport().update()

    def _schedule_navigation_hud_refresh(self) -> None:
        if not self._hud_refresh_timer.isActive():
            self._hud_refresh_timer.start()

    def set_scene_projection(self, projection: ProjectInternalSceneProjection) -> None:
        project_changed = projection.project_id != self._history_scope_id
        self._transient_projection = None
        if project_changed:
            self._history_scope_id = projection.project_id
            self._viewport_history.clear()
        incoming_ids = {node.source_view.identity.module_id for node in projection.modules}
        selected_before = self._interaction_store.snapshot().selected_identity
        for module_id in tuple(self._items):
            if module_id not in incoming_ids:
                item = self._items.pop(module_id)
                self.scene().removeItem(item)
                item.deleteLater()
        for node in projection.modules:
            module_id = node.source_view.identity.module_id
            item = self._items.get(module_id)
            if item is None:
                item = _SpatialModuleItem(node)
                item.selected_module.connect(self._select_module)
                item.activated_module.connect(self.module_activated)
                item.hovered_module.connect(self._hover_module)
                item.position_previewed.connect(self._preview_module_position)
                item.position_commit_requested.connect(self._commit_module_position_preview)
                item.position_cancelled.connect(self._cancel_module_position_preview)
                item.set_layout_authoring_enabled(self._layout_authoring_enabled)
                self.scene().addItem(item)
                self._items[module_id] = item
            else:
                item.update_projection(node)
            if self._runtime_overlay is not None:
                item.set_runtime_entity(
                    self._runtime_overlay.entity_for_module(module_id)
                )
        self._projection = projection
        if selected_before and selected_before not in incoming_ids:
            self._interaction_store.clear()
            self.module_selected.emit("")
        self._rebuild_editing_relations()
        self._rebuild_runtime_paths()
        current_viewport = self._viewport_store.snapshot()
        self._ensure_pan_extent(current_viewport)
        self._sync_item_visual_state()
        if project_changed or not self._viewport_history.snapshot().entries:
            self.reset_project_view()
        else:
            # Project-owned module edits update scene items in place while the
            # user's current camera, semantic zoom band and unaffected selection
            # remain stable. Spatial editing metadata never changes RuntimePlan.
            self._apply_viewport_snapshot(current_viewport)
            self.viewport_snapshot_changed.emit(current_viewport)
            self._refresh_navigation_hud()

    def _display_projection(self) -> ProjectInternalSceneProjection | None:
        return self._transient_projection or self._projection

    @staticmethod
    def _projection_node_centers(
        projection: ProjectInternalSceneProjection,
    ) -> dict[str, QPointF]:
        return {
            node.visual_entity_id: QPointF(
                node.anchor_x + node.width / 2.0,
                node.anchor_y + node.height / 2.0,
            )
            for node in projection.modules
        }

    def _rebuild_editing_relations(self) -> None:
        projection = self._display_projection()
        incoming = {
            relation.relation_id: relation
            for relation in (projection.editing_relations if projection else ())
        }
        for relation_id in tuple(self._relation_items):
            if relation_id not in incoming:
                item = self._relation_items.pop(relation_id)
                self.scene().removeItem(item)
        for relation_id, projection_item in incoming.items():
            line = self._relation_items.get(relation_id)
            if line is None:
                line = _SpatialEditingRelationLineItem(projection_item)
                self.scene().addItem(line)
                self._relation_items[relation_id] = line
            else:
                line.set_projection(projection_item)
        self._update_editing_relation_geometry()
        self._sync_relation_visual_state()

    def _update_editing_relation_geometry(self) -> None:
        projection = self._display_projection()
        if projection is None:
            return
        centers = self._projection_node_centers(projection)
        by_id = {item.relation_id: item for item in projection.editing_relations}
        for relation_id, line in self._relation_items.items():
            relation = by_id.get(relation_id)
            if relation is None:
                continue
            source = centers.get(relation.source_visual_entity_id)
            target = centers.get(relation.target_visual_entity_id)
            if source is None or target is None:
                continue
            line.setLine(source.x(), source.y(), target.x(), target.y())

    def _sync_relation_visual_state(self) -> None:
        interaction = self._interaction_store.snapshot()
        selected = str(interaction.selected_identity or "")
        focused = str(interaction.camera_focus_target or "")
        emphasized_ids = {
            f"spatial:module:{identity}"
            for identity in (selected, focused)
            if identity
        }
        for item in self._relation_items.values():
            relation = item.projection
            item.set_emphasized(
                relation.source_visual_entity_id in emphasized_ids
                or relation.target_visual_entity_id in emphasized_ids
            )

    def _preview_module_position(self, module_id: str, x: float, y: float) -> None:
        projection = self._projection
        if not self._layout_authoring_enabled or projection is None:
            return
        try:
            self._transient_projection = project_internal_scene_with_module_position(
                projection, module_id, x=float(x), y=float(y)
            )
        except KeyError:
            return
        moved = self._items.get(module_id)
        if moved is not None:
            moved.set_transient_position(float(x), float(y))
        self._sync_transient_layout_surfaces()

    def _commit_module_position_preview(
        self, module_id: str, x: float, y: float
    ) -> None:
        projection = self._transient_projection
        if not self._layout_authoring_enabled or projection is None:
            self.cancel_module_layout_preview()
            return
        self.module_position_commit_requested.emit(module_id, float(x), float(y))
        # Product wiring refreshes the authoritative project projection
        # synchronously after an accepted or rejected command. When no command
        # consumer exists, never leave the preview behind as Qt-only truth.
        if self._transient_projection is projection:
            self.cancel_module_layout_preview()

    def _cancel_module_position_preview(self, module_id: str) -> None:
        del module_id
        self._transient_projection = None
        projection = self._projection
        if projection is not None:
            for node in projection.modules:
                item = self._items.get(node.source_view.identity.module_id)
                if item is not None:
                    item.update_projection(node)
        self._sync_transient_layout_surfaces()

    def cancel_module_layout_preview(self) -> None:
        self._cancel_module_position_preview("")

    def _sync_transient_layout_surfaces(self) -> None:
        self._update_editing_relation_geometry()
        self._update_runtime_path_geometry()
        self._ensure_pan_extent(self._viewport_store.snapshot())
        self._refresh_navigation_hud()
        self.viewport().update()

    def set_runtime_overlay(self, snapshot: SpatialRuntimeOverlaySnapshot | None) -> None:
        projection = self._projection
        if snapshot is not None and (
            not snapshot.accepted
            or projection is None
            or snapshot.project_id != projection.project_id
        ):
            return
        self._pending_runtime_overlay = snapshot
        if not self._runtime_overlay_timer.isActive():
            self._runtime_overlay_timer.start()

    def clear_runtime_overlay(self) -> None:
        self._pending_runtime_overlay = None
        self._runtime_overlay = None
        self._failure_drilldown = None
        self._clear_scene_diagnostic_paths()
        for item in self._items.values():
            item.set_runtime_entity(None)
        self._rebuild_runtime_paths()
        self.viewport().update()

    def _apply_pending_runtime_overlay(self) -> None:
        snapshot = self._pending_runtime_overlay
        self._pending_runtime_overlay = None
        self._runtime_overlay = snapshot
        if self._failure_drilldown is not None and (
            snapshot is None
            or self._failure_drilldown.run_id != snapshot.run_id
            or self._failure_drilldown.view_revision != snapshot.view_revision
            or self._failure_drilldown.trace_revision != snapshot.trace_revision
            or self._failure_drilldown.topology_revision != snapshot.topology_revision
        ):
            self._failure_drilldown = None
            self._clear_scene_diagnostic_paths()
        for module_id, item in self._items.items():
            item.set_runtime_entity(
                snapshot.entity_for_module(module_id) if snapshot is not None else None
            )
        self._rebuild_runtime_paths()
        self.viewport().update()
        self._refresh_navigation_hud()

    def set_failure_drilldown(
        self,
        snapshot: FailureEvidenceDrilldownSnapshot | None,
    ) -> None:
        overlay = self._runtime_overlay
        if snapshot is not None and (
            not snapshot.accepted
            or overlay is None
            or snapshot.project_id != overlay.project_id
            or snapshot.run_id != overlay.run_id
            or snapshot.view_revision != overlay.view_revision
            or snapshot.trace_revision != overlay.trace_revision
            or snapshot.topology_revision != overlay.topology_revision
        ):
            snapshot = None
        self._failure_drilldown = snapshot
        self._apply_failure_path_styles()
        self._rebuild_scene_diagnostic_paths()
        if snapshot is not None and snapshot.accepted:
            self._focus_scene_diagnostic(snapshot)
        self.viewport().update()
        self._refresh_navigation_hud()

    def clear_failure_drilldown(self) -> None:
        self.set_failure_drilldown(None)

    def _apply_failure_path_styles(self) -> None:
        blocked = {
            item.path_id: item.reason
            for item in (self._failure_drilldown.blocked_paths if self._failure_drilldown else ())
        }
        for path_id, item in self._runtime_path_items.items():
            item.set_blocked_by_failure(path_id in blocked, blocked.get(path_id, ""))

    def _clear_scene_diagnostic_paths(self) -> None:
        if not hasattr(self, "_diagnostic_path_items"):
            return
        for item in tuple(self._diagnostic_path_items.values()):
            self.scene().removeItem(item)
        self._diagnostic_path_items.clear()

    def _rebuild_scene_diagnostic_paths(self) -> None:
        snapshot = self._failure_drilldown
        # A selected diagnostic is contextual and Scene-first in RUN/DEBUG.
        # It is bounded to the current snapshot and disappears when selection clears.
        show = bool(snapshot is not None and snapshot.accepted)
        incoming = {
            item.path_id: item
            for item in (snapshot.diagnostic_paths if show and snapshot is not None else ())
            if item.mapped
        }
        for path_id in tuple(self._diagnostic_path_items):
            if path_id not in incoming:
                item = self._diagnostic_path_items.pop(path_id)
                self.scene().removeItem(item)
        for path_id, projection in incoming.items():
            item = self._diagnostic_path_items.get(path_id)
            if item is None:
                item = _SpatialDiagnosticPathLineItem(projection)
                self.scene().addItem(item)
                self._diagnostic_path_items[path_id] = item
            else:
                item.set_projection(projection)
        self._update_scene_diagnostic_path_geometry()

    def _update_scene_diagnostic_path_geometry(self) -> None:
        if not hasattr(self, "_diagnostic_path_items"):
            return
        projection = self._display_projection()
        if projection is None:
            return
        centers = self._projection_node_centers(projection)
        for item in self._diagnostic_path_items.values():
            source = centers.get(item.projection.source_visual_entity_id)
            target = centers.get(item.projection.target_visual_entity_id)
            if source is not None and target is not None:
                item.setLine(source.x(), source.y(), target.x(), target.y())

    def _focus_scene_diagnostic(self, snapshot: FailureEvidenceDrilldownSnapshot) -> None:
        # ProjectInternalSemanticCanvas owns module-level selection only.  It must
        # use its local item/index and interaction APIs rather than the Unified
        # Canvas project/module maps.
        candidates = snapshot.focus_visual_entity_ids or (
            snapshot.selected_visual_entity_id,
        )
        prefix = "spatial:module:"
        for visual_id in candidates:
            if not visual_id.startswith(prefix):
                continue
            module_id = visual_id[len(prefix) :]
            if module_id not in self._items:
                continue
            self._select_module(module_id)
            self.focus_selected_module()
            return

    def _rebuild_runtime_paths(self) -> None:
        overlay = self._runtime_overlay
        incoming = {path.path_id: path for path in (overlay.paths if overlay else ())}
        for path_id in tuple(self._runtime_path_items):
            if path_id not in incoming:
                item = self._runtime_path_items.pop(path_id)
                item.setParentItem(None)
                self.scene().removeItem(item)
        for path_id, projection in incoming.items():
            item = self._runtime_path_items.get(path_id)
            if item is None:
                item = _SpatialRuntimeLineItem(projection)
                self.scene().addItem(item)
                self._runtime_path_items[path_id] = item
            else:
                item.set_projection(projection)
        self._update_runtime_path_geometry()
        self._apply_failure_path_styles()
        active_ids = [
            path_id
            for path_id, item in sorted(self._runtime_path_items.items())
            if item.projection.state is SpatialRuntimeState.ACTIVE
        ]
        animated_ids = set(
            active_ids[: self._display_preferences.max_animated_runtime_paths]
        )
        for path_id, item in self._runtime_path_items.items():
            item.set_motion_enabled(
                not self._display_preferences.reduced_motion
                and path_id in animated_ids
            )
        self._sync_runtime_animation_timer()

    def _update_runtime_path_geometry(self) -> None:
        projection = self._display_projection()
        if projection is None:
            return
        centers = self._projection_node_centers(projection)
        for item in self._runtime_path_items.values():
            path = item.projection
            source = centers.get(path.source_visual_entity_id)
            target = centers.get(path.target_visual_entity_id)
            if source is None or target is None:
                continue
            item.setLine(source.x(), source.y(), target.x(), target.y())

    def _sync_runtime_animation_timer(self) -> None:
        should_run = (
            self.isVisible()
            and not self._display_preferences.reduced_motion
            and any(item.animated for item in self._runtime_path_items.values())
        )
        if should_run:
            if not self._runtime_animation_timer.isActive():
                self._runtime_animation_timer.start()
        else:
            self._runtime_animation_timer.stop()

    def _advance_runtime_paths(self) -> None:
        if not self.isVisible() or self._display_preferences.reduced_motion:
            self._runtime_animation_timer.stop()
            return
        active = False
        for item in self._runtime_path_items.values():
            if item.animated:
                item.advance_signal()
                active = True
        if not active:
            self._runtime_animation_timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self._sync_runtime_animation_timer()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._runtime_animation_timer.stop()
        super().hideEvent(event)

    def set_status_overlay(self, snapshot: SpatialModuleStatusOverlaySnapshot) -> None:
        projection = self._projection
        if projection is None or snapshot.project_id != projection.project_id:
            return
        self._pending_status = snapshot
        if not self._status_timer.isActive():
            self._status_timer.start()

    def _apply_pending_status(self) -> None:
        snapshot = self._pending_status
        self._pending_status = None
        if snapshot is None:
            return
        status_by_id: Mapping[str, ReadonlyStatusBadge] = {
            status.module_id: status.badge for status in snapshot.modules
        }
        for module_id, item in self._items.items():
            badge = status_by_id.get(module_id)
            if badge is not None:
                item.set_status_badge(badge)
        self.viewport().update()

    def selected_module_id(self) -> str:
        return self._interaction_store.snapshot().selected_identity

    def activate_selected_module(self) -> bool:
        module_id = self.selected_module_id()
        if not module_id or module_id not in self._items:
            return False
        self.module_activated.emit(module_id)
        return True

    def _set_presentation_module_owner(
        self,
        module_id: str,
        *,
        acquisition_source: PresentationFocusAcquisitionSource = (
            PresentationFocusAcquisitionSource.CAMERA_LENS
        ),
    ) -> bool:
        """Compatibility hook for canvases without presentation-owner state.

        ``ProjectInternalSemanticCanvas`` remains a standalone compatibility
        surface.  Failure-focus and module-focus code can call the shared hook,
        while the Unified canvas owns the real presentation-focus contract.
        """

        del module_id, acquisition_source
        return False

    def focus_selected_module(self) -> bool:
        module_id = self.selected_module_id()
        item = self._items.get(module_id)
        if item is None:
            return False
        self._set_presentation_module_owner(module_id)
        interaction = self._interaction_store.focus_camera_on(module_id)
        self.interaction_snapshot_changed.emit(interaction)
        center = item.sceneBoundingRect().center()
        snapshot = self._viewport_store.update(
            center_x=center.x(),
            center_y=center.y(),
            zoom=max(1.18, self._viewport_store.snapshot().zoom),
        )
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("focus")
        return True

    def reset_project_view(self) -> None:
        center = self.scene().itemsBoundingRect().center() if self._items else QPointF(0.0, 0.0)
        self._interaction_store.clear()
        snapshot = self._viewport_store.update(center_x=center.x(), center_y=center.y(), zoom=0.72)
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._sync_item_visual_state()
        self._commit_viewport_history("reset")

    def _select_module(self, module_id: str) -> None:
        interaction = self._interaction_store.select(module_id)
        self._sync_item_visual_state()
        self.module_selected.emit(module_id)
        self.interaction_snapshot_changed.emit(interaction)
        self._refresh_navigation_hud()

    def _hover_module(self, module_id: str) -> None:
        interaction = self._interaction_store.hover(module_id)
        self.interaction_snapshot_changed.emit(interaction)

    def _sync_item_visual_state(self) -> None:
        selected = self._interaction_store.snapshot().selected_identity
        band = self._viewport_store.snapshot().semantic_band
        for module_id, item in self._items.items():
            item.set_semantic_band(band)
            item.set_visual_selection(module_id == selected, bool(selected and module_id != selected))
        self._sync_relation_visual_state()

    def _content_scene_rect(self) -> SpatialRectProjection:
        rect = self.scene().itemsBoundingRect()
        if not rect.isValid() or rect.isEmpty():
            return SpatialRectProjection(-100.0, -100.0, 200.0, 200.0)
        return _qrect_projection(rect)

    def _ensure_pan_extent(self, snapshot: SpatialInternalViewportSnapshot) -> None:
        existing_qrect = self.scene().sceneRect()
        existing = (
            _qrect_projection(existing_qrect)
            if existing_qrect.isValid() and not existing_qrect.isEmpty()
            else None
        )
        expanded = expanded_spatial_scene_rect(
            content_rect=self._content_scene_rect(),
            center_x=snapshot.center_x,
            center_y=snapshot.center_y,
            viewport_width_px=self.viewport().width(),
            viewport_height_px=self.viewport().height(),
            zoom=snapshot.zoom,
            existing_rect=existing,
        )
        self.scene().setSceneRect(_qrect_from_projection(expanded))

    def _apply_viewport_snapshot(self, snapshot: SpatialInternalViewportSnapshot) -> None:
        self._ensure_pan_extent(snapshot)
        self.setTransform(QTransform.fromScale(snapshot.zoom, snapshot.zoom))
        self.centerOn(snapshot.center_x, snapshot.center_y)
        self._sync_item_visual_state()
        self._position_navigation_hud()
        self._refresh_navigation_hud()

    def _viewport_scene_rect(self) -> SpatialRectProjection:
        rect = self.mapToScene(self.viewport().rect()).boundingRect()
        return SpatialRectProjection(rect.x(), rect.y(), rect.width(), rect.height())

    def _refresh_navigation_hud(self) -> None:
        projection = self._display_projection()
        if projection is None:
            self._navigation_hud.set_minimap_snapshot(None)
            self._navigation_hud.set_history_snapshot(self._viewport_history.snapshot())
            return
        failed_ids = []
        if self._failure_drilldown is not None and self._failure_drilldown.accepted:
            failed_ids.append(self._failure_drilldown.selected_visual_entity_id)
        runtime_revision = (
            max(
                self._runtime_overlay.view_revision,
                self._runtime_overlay.trace_revision,
                self._runtime_overlay.topology_revision,
            )
            if self._runtime_overlay is not None
            else 0
        )
        minimap = build_internal_minimap_snapshot(
            projection,
            viewport_rect=self._viewport_scene_rect(),
            interaction=self._interaction_store.snapshot(),
            failed_visual_entity_ids=failed_ids,
            viewport_revision=self._viewport_store.snapshot().viewport_revision,
            runtime_revision=runtime_revision,
        )
        self._navigation_hud.set_minimap_snapshot(minimap)
        self._navigation_hud.set_history_snapshot(self._viewport_history.snapshot())

    def _commit_viewport_history(self, reason: str) -> None:
        projection = self._projection
        if projection is None:
            return
        viewport = self._viewport_store.snapshot()
        if reason == "zoom":
            band = getattr(viewport.semantic_band, "value", str(viewport.semantic_band))
            if not zoom_history_checkpoint_is_meaningful(
                self._viewport_history.snapshot(),
                surface=SpatialViewportSurface.PROJECT_INTERNAL,
                scope_id=projection.project_id,
                zoom=viewport.zoom,
                semantic_band=band,
            ):
                self._refresh_navigation_hud()
                return
        viewport_history_record_from_snapshot(
            self._viewport_history,
            surface=SpatialViewportSurface.PROJECT_INTERNAL,
            scope_id=projection.project_id,
            viewport=viewport,
            interaction=self._interaction_store.snapshot(),
            reason=reason,
        )
        self._refresh_navigation_hud()

    def _restore_history_entry(self, entry) -> bool:
        projection = self._projection
        if (
            entry is None
            or projection is None
            or entry.surface is not SpatialViewportSurface.PROJECT_INTERNAL
            or entry.scope_id != projection.project_id
        ):
            return False
        snapshot = self._viewport_store.update(
            center_x=entry.center_x,
            center_y=entry.center_y,
            zoom=entry.zoom,
        )
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._refresh_navigation_hud()
        return True

    def restore_previous_viewport(self) -> bool:
        return self._restore_history_entry(self._viewport_history.back())

    def restore_next_viewport(self) -> bool:
        return self._restore_history_entry(self._viewport_history.forward())

    def _center_from_minimap(self, x: float, y: float) -> None:
        snapshot = self._viewport_store.update(center_x=x, center_y=y)
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("minimap")

    def _position_navigation_hud(self) -> None:
        hud = self._navigation_hud
        hud.adjustSize()
        margin = 12
        hud.move(
            max(margin, self.viewport().width() - hud.width() - margin),
            max(margin, self.viewport().height() - hud.height() - margin),
        )
        hud.show()
        hud.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._ensure_pan_extent(self._viewport_store.snapshot())
        self._position_navigation_hud()
        self._refresh_navigation_hud()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt override
        if watched is self.viewport() and event.type() in {QEvent.Resize, QEvent.Show}:
            QTimer.singleShot(0, self._position_navigation_hud)
        return super().eventFilter(watched, event)

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802 - Qt override
        super().scrollContentsBy(dx, dy)
        self._position_navigation_hud()

    def _finish_wheel_zoom_gesture(self) -> None:
        self._wheel_anchor_view = None
        self._wheel_anchor_scene = None
        self._commit_viewport_history("zoom")

    def _fixed_wheel_gesture_anchor(self, event: QWheelEvent) -> tuple[QPoint, QPointF]:
        anchor_view = event.position().toPoint()
        current_view = self._wheel_anchor_view
        if (
            current_view is None
            or self._wheel_anchor_scene is None
            or (anchor_view - current_view).manhattanLength() > 2
            or not self._viewport_history_timer.isActive()
        ):
            self._wheel_anchor_view = QPoint(anchor_view)
            self._wheel_anchor_scene = QPointF(self.mapToScene(anchor_view))
        return QPoint(self._wheel_anchor_view), QPointF(self._wheel_anchor_scene)

    def _apply_anchored_wheel_zoom(self, event: QWheelEvent, factor: float):
        current = self._viewport_store.snapshot()
        target_zoom = clamped_zoom_target(
            current_zoom=current.zoom,
            factor=factor,
            minimum=MIN_SPATIAL_ZOOM,
            maximum=MAX_SPATIAL_ZOOM,
        )
        if target_zoom is None:
            return current

        anchor_view, anchor_before = self._fixed_wheel_gesture_anchor(event)
        snapshot = self._viewport_store.update(zoom=target_zoom)

        previous_anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        try:
            self.setTransform(QTransform.fromScale(snapshot.zoom, snapshot.zoom))
        finally:
            self.setTransformationAnchor(previous_anchor)

        anchor_after = self.mapToScene(anchor_view)
        center_after = self.mapToScene(self.viewport().rect().center())
        target = anchored_zoom_center(
            anchor_before_x=anchor_before.x(),
            anchor_before_y=anchor_before.y(),
            anchor_after_x=anchor_after.x(),
            anchor_after_y=anchor_after.y(),
            center_after_x=center_after.x(),
            center_after_y=center_after.y(),
        )
        snapshot = self._viewport_store.update(center_x=target.x, center_y=target.y)
        self._ensure_pan_extent(snapshot)
        self.centerOn(snapshot.center_x, snapshot.center_y)

        # QGraphicsView centers through integer scrollbars. Record the camera that
        # Qt actually achieved, but never issue a second centerOn() for the same
        # unrepresentable sub-pixel target. The fixed gesture anchor prevents that
        # one-pixel quantization from accumulating across wheel events.
        actual_center = self.mapToScene(self.viewport().rect().center())
        snapshot = self._viewport_store.update(
            center_x=actual_center.x(),
            center_y=actual_center.y(),
        )

        self._sync_item_visual_state()
        self._position_navigation_hud()
        self._schedule_navigation_hud_refresh()
        self._viewport_history_timer.start()
        return snapshot

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        factor = _spatial_wheel_factor(self.input_profile, event)
        if factor is None:
            super().wheelEvent(event)
            return
        snapshot = self._apply_anchored_wheel_zoom(event, factor)
        self.viewport_snapshot_changed.emit(snapshot)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if _spatial_pan_gesture_allowed(
            self,
            event,
            self.input_profile,
            space_pressed=self._space_pressed,
        ):
            self._manual_pan_active = True
            self._pan_button_name = shared_button_name(event.button())
            self._last_pan_pos = event.position().toPoint()
            self.viewport().setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            item = self.itemAt(event.position().toPoint())
            if isinstance(item, _SpatialRuntimeLineItem):
                self.runtime_fact_selected.emit("path", item.projection.path_id)
                event.accept()
                return
            if isinstance(item, _SpatialModuleItem) and item.runtime_entity is not None:
                self.runtime_fact_selected.emit("entity", item.runtime_entity.visual_entity_id)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if self._manual_pan_active:
            current = event.position().toPoint()
            delta = current - self._last_pan_pos
            self._last_pan_pos = current
            targets = grab_pan_scroll_targets(
                horizontal_value=self.horizontalScrollBar().value(),
                vertical_value=self.verticalScrollBar().value(),
                delta_x=delta.x(),
                delta_y=delta.y(),
            )
            self.horizontalScrollBar().setValue(targets.horizontal)
            self.verticalScrollBar().setValue(targets.vertical)
            center = self.mapToScene(self.viewport().rect().center())
            snapshot = self._viewport_store.update(center_x=center.x(), center_y=center.y())
            self._ensure_pan_extent(snapshot)
            self.viewport_snapshot_changed.emit(snapshot)
            self._position_navigation_hud()
            self._schedule_navigation_hud_refresh()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if (
            self._manual_pan_active
            and shared_button_name(event.button()) == self._pan_button_name
        ):
            self._manual_pan_active = False
            self._pan_button_name = ""
            self.viewport().unsetCursor()
            self._commit_viewport_history("pan")
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key_Space:
            self._space_pressed = True
        if event.modifiers() & Qt.AltModifier and event.key() == Qt.Key_Left:
            if self.restore_previous_viewport():
                event.accept()
                return
        if event.modifiers() & Qt.AltModifier and event.key() == Qt.Key_Right:
            if self.restore_next_viewport():
                event.accept()
                return
        if event.key() in {Qt.Key_Return, Qt.Key_Enter} and self.activate_selected_module():
            event.accept()
            return
        if event.key() == Qt.Key_F and self.focus_selected_module():
            event.accept()
            return
        if event.key() in {Qt.Key_Plus, Qt.Key_Equal}:
            snapshot = self._viewport_store.zoom_by(1.12)
            self._apply_viewport_snapshot(snapshot)
            self.viewport_snapshot_changed.emit(snapshot)
            self._viewport_history_timer.start()
            event.accept()
            return
        if event.key() == Qt.Key_Minus:
            snapshot = self._viewport_store.zoom_by(1.0 / 1.12)
            self._apply_viewport_snapshot(snapshot)
            self.viewport_snapshot_changed.emit(snapshot)
            self._viewport_history_timer.start()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key_Space:
            self._space_pressed = False
        super().keyReleaseEvent(event)


UNIFIED_HIERARCHICAL_SCENE_CANVAS_CONTRACT = (
    "one_qgraphics_scene_one_spatial_camera_world_project_modules_runtime_failure_v0_1"
)


class UnifiedHierarchicalSceneCanvas(ProjectSemanticCanvas):
    """Single default QGraphicsScene for world and selected-project internals.

    The canvas composes immutable editing projections and authoritative read-only
    runtime overlays.  Route changes are supplied by ProjectNavigationStore; the
    canvas never changes Blueprint/RuntimePlan semantics or owns execution state.
    """

    module_selected = Signal(str)
    module_activated = Signal(str)
    module_editor_requested = Signal(str)
    module_position_commit_requested = Signal(str, str, float, float)
    presentation_project_owner_changed = Signal(str)
    presentation_module_owner_changed = Signal(str, str)
    runtime_fact_selected = Signal(str, str)
    semantic_context_changed = Signal(object)
    task_flow_node_selected = Signal(str)
    task_flow_edit_requested = Signal(str)
    l4_node_selected = Signal(str, str)
    l4_edit_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        # ProjectSemanticCanvas.__init__ applies its initial viewport and calls
        # the virtual visual-state hook, so establish the pure Python defaults
        # needed by the Unified override before QWidget construction completes.
        self._unified_semantic_band = UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW
        self._module_band = ProjectInternalZoomBand.PROJECT_INTERNALS
        self._semantic_lod_rebuild_active = False
        self._navigation_state: NavigationState | None = None
        self._semantic_context_snapshot: UnifiedSemanticContextSnapshot | None = None
        # Unified projection changes are committed as one observable transaction.
        # Base-class helpers call virtual HUD/context hooks, so those hooks must not
        # inspect linked unified state until the whole projection is coherent.
        self._unified_projection_commit_in_progress = False
        # ProjectSemanticCanvas.__init__ applies the initial viewport and reaches
        # _update_semantic_context_indicator through virtual hooks.  That override
        # needs the active project identity before the base QWidget constructor
        # completes.  Keep _module_items after super(): its absence intentionally
        # guards the remaining unified visual synchronization during construction.
        self._active_project_id = ""
        self._presentation_module_id = ""
        self._presentation_focus_state = PresentationFocusState()
        self._last_semantic_transition_viewport_revision = -1
        self._presentation_probe_scene_pos: QPointF | None = None
        self._module_drag_focus_locked = False
        self._module_owner_by_id: dict[str, str] = {}
        self._module_layout_authoring_enabled = False
        super().__init__(parent)
        self.setObjectName("UnifiedHierarchicalSceneCanvas")
        self.setAccessibleName("统一项目与模块空间画布")
        self._unified_projection: UnifiedHierarchicalSceneProjection | None = None
        self._structural_visual_projection: StructuralVisualProjection | None = None
        self._internal_projection: ProjectInternalSceneProjection | None = None
        self._project_internals_by_id: dict[str, ProjectInternalSceneProjection] = {}
        self._transient_internal_projection: ProjectInternalSceneProjection | None = None
        self._module_nodes_by_id: dict[str, SpatialModuleNodeProjection] = {}
        self._structural_content_items: dict[str, _SpatialStructuralContentItem] = {}
        self._module_items: dict[str, _SpatialModuleItem] = {}
        self._module_cluster_hull_items: dict[str, _SpatialModuleClusterHullItem] = {}
        self._module_local_ecology_items: dict[str, _SpatialModuleLocalEcologyItem] = {}
        self._module_local_ecology_layout_revision = 0
        self._module_local_ecology_signature: tuple[object, ...] = ()
        self._l4_projections_by_module_id: dict[str, L4ReadOnlyProjection] = {}
        self._l4_node_items: dict[str, _SpatialL4NodeItem] = {}
        self._l4_edge_items: dict[str, _SpatialL4EdgeItem] = {}
        self._l4_unavailable_item: _SpatialL4UnavailableItem | None = None
        self._l4_layout_revision = 0
        self._l4_signature: tuple[object, ...] = ()
        self._task_flow_node_items: dict[str, _SpatialTaskFlowNodeItem] = {}
        self._task_flow_edge_items: dict[str, _SpatialTaskFlowEdgeItem] = {}
        self._live_orchestrator_projections: dict[str, LiveOrchestratorProjection] = {}
        self._module_aggregate_items: dict[str, _SpatialAggregateItem] = {}
        self._last_module_materialization_plan = SpatialMaterializationPlan(0, (), (), ())
        self._module_status_badges: dict[str, ReadonlyStatusBadge] = {}
        self._editing_relation_items: dict[str, _SpatialEditingRelationLineItem] = {}
        self._reference_endpoint_items: dict[str, _SpatialReferenceEndpointItem] = {}
        self._relation_diagnostic_items: dict[str, _SpatialRelationDiagnosticItem] = {}
        self._runtime_micro_items: dict[str, _SpatialRuntimeMicroNodeItem] = {}
        self._runtime_path_items: dict[str, _SpatialRuntimeLineItem] = {}
        self._runtime_spatial_channels: dict[str, RuntimeSpatialChannelsSnapshot] = {}
        self._runtime_spatial_channels_authoritative = False
        self._runtime_topology_channel_items: dict[str, _SpatialTopologyChannelLineItem] = {}
        self._runtime_trace_event_items: dict[str, _SpatialTraceEventLineItem] = {}
        self._diagnostic_path_items: dict[str, _SpatialDiagnosticPathLineItem] = {}
        self._trace_cursor_item = _SpatialTraceCursorItem()
        self.scene().addItem(self._trace_cursor_item)
        self._pending_module_status: SpatialModuleStatusOverlaySnapshot | None = None
        self._failure_drilldown: FailureEvidenceDrilldownSnapshot | None = None
        self._same_space_mode_projection = resolve_same_space_mode_projection(
            WorkspaceMode.EDIT,
            runtime_active=False,
            formal_workspace=False,
        )
        # The unified product opens at the true L0 world density.  Historical
        # standalone canvases keep their own default zoom; only this authoritative
        # Scene changes its initial camera.
        initial_world = self._viewport_store.update(zoom=0.42)
        self._apply_viewport_snapshot(initial_world)
        self._world_camera_snapshot = initial_world
        self._project_camera_snapshots: dict[str, SpatialViewportSnapshot] = {}
        self._portal_anchor_module_id = ""
        self._runtime_animation_timer = QTimer(self)
        self._runtime_animation_timer.setInterval(
            self._display_preferences.runtime_animation_interval_ms
        )
        self._runtime_animation_timer.timeout.connect(self._advance_runtime_paths)

    @property
    def unified_scene_projection(self) -> UnifiedHierarchicalSceneProjection | None:
        return self._unified_projection

    @property
    def internal_scene_projection(self) -> ProjectInternalSceneProjection | None:
        return self._internal_projection

    @property
    def structural_visual_projection(self) -> StructuralVisualProjection | None:
        return self._structural_visual_projection

    @property
    def active_project_id(self) -> str:
        return self._active_project_id

    @property
    def presentation_module_id(self) -> str:
        return str(self._presentation_module_id or "")

    @property
    def presentation_focus_state(self) -> PresentationFocusState:
        return self._presentation_focus_state

    @property
    def module_item_count(self) -> int:
        return len(self._module_items)

    @property
    def source_module_count(self) -> int:
        return len(self._module_nodes_by_id)

    @property
    def module_aggregate_item_count(self) -> int:
        return len(self._module_aggregate_items)

    @property
    def editing_relation_item_count(self) -> int:
        return len(self._editing_relation_items)

    @property
    def runtime_path_item_count(self) -> int:
        return (
            len(self._runtime_path_items)
            + len(self._runtime_topology_channel_items)
            + len(self._runtime_trace_event_items)
            + len(self._diagnostic_path_items)
        )

    @property
    def runtime_topology_channel_item_count(self) -> int:
        return len(self._runtime_topology_channel_items)

    @property
    def runtime_trace_event_item_count(self) -> int:
        return len(self._runtime_trace_event_items)

    @property
    def diagnostic_path_item_count(self) -> int:
        return len(self._diagnostic_path_items)

    @property
    def task_flow_preview_node_count(self) -> int:
        return len(self._task_flow_node_items)

    @property
    def task_flow_preview_edge_count(self) -> int:
        return len(self._task_flow_edge_items)

    def live_orchestrator_projection_for_project(
        self, project_id: str
    ) -> LiveOrchestratorProjection | None:
        return self._live_orchestrator_projections.get(str(project_id or ""))

    def performance_snapshot(self) -> Mapping[str, int]:
        snapshot = dict(ProjectSemanticCanvas.performance_snapshot(self))
        snapshot.update(
            {
                "source_modules": self.source_module_count,
                "materialized_modules": self.module_item_count,
                "module_cluster_hulls": len(self._module_cluster_hull_items),
                "module_local_ecologies": len(self._module_local_ecology_items),
                "module_local_ecology_cells": sum(
                    item.local_item_count for item in self._module_local_ecology_items.values()
                ),
                "module_local_ecology_layout_revision": self._module_local_ecology_layout_revision,
                "l4_readonly_nodes": len(self._l4_node_items),
                "l4_readonly_edges": len(self._l4_edge_items),
                "l4_layout_revision": self._l4_layout_revision,
                "task_flow_preview_nodes": self.task_flow_preview_node_count,
                "task_flow_preview_edges": self.task_flow_preview_edge_count,
                "module_aggregates": self.module_aggregate_item_count,
                "editing_relations": self.editing_relation_item_count,
                "reference_endpoints": len(self._reference_endpoint_items),
                "relation_diagnostics": len(self._relation_diagnostic_items),
                "runtime_micro_nodes": len(self._runtime_micro_items),
                "runtime_paths": self.runtime_path_item_count,
                "runtime_topology_channels": self.runtime_topology_channel_item_count,
                "runtime_trace_events": self.runtime_trace_event_item_count,
                "runtime_animation_timer_active": int(
                    self._runtime_animation_timer.isActive()
                ),
                "fact_motion_items": sum(
                    int(item.fact_motion_active) for item in self._items.values()
                ) + sum(
                    int(item.fact_motion_active) for item in self._module_items.values()
                ),
                "reduced_motion": int(self._display_preferences.reduced_motion),
            }
        )
        snapshot["active_timers"] = self.active_timer_count + int(
            self._runtime_animation_timer.isActive()
        )
        return snapshot

    def accessibility_snapshot(self) -> Mapping[str, object]:
        project_states = tuple(
            sorted(
                item.runtime_entity.visual_state.value
                for item in self._items.values()
                if item.runtime_entity is not None
            )
        )
        module_states = tuple(
            sorted(
                item.runtime_entity.visual_state.value
                for item in self._module_items.values()
                if item.runtime_entity is not None
            )
        )
        return {
            "accessible_name": self.accessibleName(),
            "description": self.accessibleDescription(),
            "semantic_band": self._unified_semantic_band.value,
            "selected_project_id": self.selected_project_id(),
            "selected_module_id": self.selected_module_id(),
            "runtime_project_states": project_states,
            "runtime_module_states": module_states,
            "reduced_motion": bool(self._display_preferences.reduced_motion),
            "motion_fact_equivalence": True,
        }

    def _project_pinned_ids(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                (*ProjectSemanticCanvas._project_pinned_ids(self), self._active_project_id)
            )
        )

    @property
    def active_viewport_history(self):
        return self.viewport_history_snapshot

    @property
    def unified_semantic_band(self) -> UnifiedSemanticZoomBand:
        return self._unified_semantic_band

    @property
    def semantic_context_snapshot(self) -> UnifiedSemanticContextSnapshot | None:
        return self._semantic_context_snapshot

    @property
    def same_space_mode_projection(self) -> SameSpaceModeProjection:
        return self._same_space_mode_projection

    def _runtime_paths_visible(self) -> bool:
        projection = getattr(self, "_same_space_mode_projection", None)
        return bool(projection is not None and projection.show_runtime_paths)

    def set_runtime_spatial_channels(self, snapshots) -> None:
        accepted: dict[str, RuntimeSpatialChannelsSnapshot] = {}
        for snapshot in tuple(snapshots or ()):
            if not isinstance(snapshot, RuntimeSpatialChannelsSnapshot):
                continue
            if not snapshot.accepted or not snapshot.project_id or not snapshot.run_id:
                continue
            accepted[snapshot.project_id] = snapshot
        self._runtime_spatial_channels = accepted
        self._runtime_spatial_channels_authoritative = True
        self._rebuild_runtime_paths()
        self.viewport().update()

    def runtime_spatial_channels_for_project(
        self, project_id: str
    ) -> RuntimeSpatialChannelsSnapshot | None:
        return self._runtime_spatial_channels.get(str(project_id or ""))

    def set_live_orchestrator_projections(
        self, projections: Mapping[str, LiveOrchestratorProjection]
    ) -> None:
        accepted: dict[str, LiveOrchestratorProjection] = {}
        for project_id, projection in projections.items():
            key = str(project_id or "")
            if not key or not isinstance(projection, LiveOrchestratorProjection):
                continue
            if projection.project_id != key:
                continue
            accepted[key] = projection
        self._live_orchestrator_projections = accepted
        self._sync_live_orchestrator_and_task_flow()
        self.viewport().update()

    def set_same_space_mode_projection(
        self, projection: SameSpaceModeProjection
    ) -> None:
        if not isinstance(projection, SameSpaceModeProjection):
            raise TypeError("projection must be SameSpaceModeProjection")
        self._same_space_mode_projection = projection
        self._rebuild_editing_relations()
        self._sync_runtime_entities_for_mode()
        self._sync_runtime_micro_items()
        self._sync_module_local_ecology_items()
        self._sync_live_orchestrator_and_task_flow()
        self._rebuild_runtime_paths()
        self._apply_failure_path_styles()
        self._sync_runtime_animation_timer()
        self.viewport().update()
        self._refresh_navigation_hud()

    def _sync_runtime_entities_for_mode(self) -> None:
        show_runtime = self._same_space_mode_projection.show_runtime_paths
        for project_id, item in self._items.items():
            overlay = self._runtime_overlays.get(project_id)
            item.set_runtime_entity(
                overlay.project_entity if (show_runtime and overlay is not None) else None
            )
        active_overlay = self._runtime_overlays.get(self._active_project_id)
        for module_id, item in self._module_items.items():
            item.set_runtime_entity(
                active_overlay.entity_for_module(module_id)
                if (show_runtime and active_overlay is not None)
                else None
            )
        self._sync_fact_motion_contexts()

    def set_navigation_context(self, state: NavigationState) -> None:
        """Consume immutable route facts without owning or mutating navigation."""

        self._navigation_state = state
        self._update_semantic_context_indicator()

    def set_spatial_display_preferences(
        self, preferences: SpatialDisplayPreferences
    ) -> None:
        super().set_spatial_display_preferences(preferences)
        self._runtime_animation_timer.setInterval(
            self._display_preferences.runtime_animation_interval_ms
        )
        self._sync_fact_motion_contexts()
        self._sync_runtime_animation_timer()

    def set_unified_scene_projection(
        self, projection: UnifiedHierarchicalSceneProjection
    ) -> None:
        """Atomically publish the owner-indexed hierarchy to the one Scene."""

        # Derive the module owner lookup before mutating observable canvas state.
        # Conflicting structural identities fail closed and leave the previous
        # hierarchy untouched.
        module_owner_by_id = derive_unified_module_owner_index(projection)
        focus_before = self._presentation_focus_state
        old_owner = focus_before.project_id
        requested_owner = projection.active_project_id
        focus_owner_available = (
            focus_before.project_id
            and any(
                item.project_id == focus_before.project_id
                for item in projection.project_internals
            )
        )
        restoring_presentation_owner = bool(
            focus_owner_available
            and (
                requested_owner == focus_before.project_id
                or (
                    not requested_owner
                    and (
                        focus_before.interaction_locked
                        or self.viewport_snapshot.zoom > UNIFIED_L1_TO_L0_EXIT_ZOOM
                    )
                )
            )
        )
        if restoring_presentation_owner:
            requested_owner = focus_before.project_id
        if requested_owner != projection.active_project_id:
            requested_internal = next(
                (
                    item
                    for item in projection.project_internals
                    if item.project_id == requested_owner
                ),
                None,
            )
            projection = unified_hierarchical_scene_with_presentation_owner(
                projection,
                active_project_id=requested_owner,
                active_project=requested_internal,
            )
        if old_owner != requested_owner:
            self._save_camera_for_scope(old_owner)

        self._unified_projection_commit_in_progress = True
        try:
            self._unified_projection = projection
            self._structural_visual_projection = build_structural_visual_projection(
                projection
            )
            self._project_internals_by_id = {
                item.project_id: item for item in projection.project_internals
            }
            self._module_owner_by_id = module_owner_by_id
            self._internal_projection = self._project_internals_by_id.get(
                requested_owner
            )
            self._transient_internal_projection = None
            requested_module = (
                focus_before.module_id
                if (
                    restoring_presentation_owner
                    and self._module_owner_by_id.get(focus_before.module_id)
                    == requested_owner
                )
                else ""
            )
            self._commit_presentation_focus(
                project_id=requested_owner,
                module_id=requested_module,
                acquisition_source=(
                    focus_before.acquisition_source
                    if (
                        restoring_presentation_owner
                        and focus_before.interaction_locked
                    )
                    else PresentationFocusAcquisitionSource.PROJECTION_RESTORE
                    if restoring_presentation_owner
                    else PresentationFocusAcquisitionSource.EXPLICIT_NAVIGATION
                    if requested_owner
                    else PresentationFocusAcquisitionSource.NONE
                ),
                interaction_locked=bool(
                    restoring_presentation_owner
                    and focus_before.interaction_locked
                ),
            )
            self._reconcile_interaction_for_owner_transition(
                old_owner=old_owner,
                new_owner=requested_owner,
                preserve_deep_context=restoring_presentation_owner,
            )
            self._assert_unified_projection_state_consistent()

            ProjectSemanticCanvas.set_scene_projection(self, projection.world)
            self._sync_structural_content_items()
            self._sync_world_relation_markers()
            if old_owner != self._active_project_id:
                self._restore_camera_for_scope(self._active_project_id)
            self._rebuild_modules(sync_visual=False)
            self._sync_live_orchestrator_and_task_flow()
            self._sync_runtime_micro_items()
            self._sync_item_visual_state()
            self._ensure_pan_extent(self.viewport_snapshot)
            self._assert_unified_projection_state_consistent()
        finally:
            self._unified_projection_commit_in_progress = False

        self._refresh_navigation_hud()

    def presentation_project_id(self) -> str:
        return str(self._active_project_id or "")

    def presentation_module_owner_id(self) -> str:
        return str(self._presentation_module_id or "")

    def _commit_presentation_focus(
        self,
        *,
        project_id: str,
        module_id: str,
        acquisition_source: PresentationFocusAcquisitionSource,
        interaction_locked: bool,
    ) -> bool:
        project = str(project_id or "")
        module = str(module_id or "")
        if project and project not in self._project_internals_by_id:
            return False
        if module and self._module_owner_by_id.get(module) != project:
            return False
        current = self._presentation_focus_state
        project_changed = project != current.project_id
        changed = (
            project_changed
            or module != current.module_id
            or acquisition_source is not current.acquisition_source
            or bool(interaction_locked) != current.interaction_locked
        )
        if not changed:
            return False
        if project_changed:
            acquired_viewport_revision = (
                self.viewport_snapshot.viewport_revision if project else -1
            )
        else:
            acquired_viewport_revision = (
                current.project_acquired_viewport_revision
            )
        self._presentation_focus_state = PresentationFocusState(
            project_id=project,
            module_id=module,
            acquisition_source=acquisition_source,
            revision=current.revision + 1,
            interaction_locked=bool(interaction_locked),
            project_acquired_viewport_revision=acquired_viewport_revision,
        )
        self._active_project_id = project
        self._presentation_module_id = module
        return True

    def _lock_presentation_focus(
        self,
        *,
        project_id: str,
        module_id: str = "",
        acquisition_source: PresentationFocusAcquisitionSource,
    ) -> bool:
        project = str(project_id or "")
        module = str(module_id or "")
        if not project or project not in self._project_internals_by_id:
            return False
        if module and self._module_owner_by_id.get(module) != project:
            return False
        project_changed = self._set_presentation_project_owner(
            project,
            preserve_deep_context=True,
            acquisition_source=acquisition_source,
        )
        module_changed = self._set_presentation_module_owner(
            module,
            acquisition_source=acquisition_source,
        )
        locked = self._commit_presentation_focus(
            project_id=project,
            module_id=module,
            acquisition_source=acquisition_source,
            interaction_locked=True,
        )
        return project_changed or module_changed or locked

    def _unlock_presentation_focus(self) -> bool:
        current = self._presentation_focus_state
        if not current.interaction_locked:
            return False
        return self._commit_presentation_focus(
            project_id=current.project_id,
            module_id=current.module_id,
            acquisition_source=current.acquisition_source,
            interaction_locked=False,
        )

    def _set_presentation_module_owner(
        self,
        module_id: str,
        *,
        acquisition_source: PresentationFocusAcquisitionSource = (
            PresentationFocusAcquisitionSource.CAMERA_LENS
        ),
    ) -> bool:
        """Set the camera-lens module owner without mutating selection or route."""

        target = str(module_id or "")
        if target:
            owner = str(self._module_owner_by_id.get(target, "") or "")
            if owner != self._active_project_id or target not in self._module_nodes_by_id:
                return False
        if target == self._presentation_module_id:
            return False
        self._commit_presentation_focus(
            project_id=self._active_project_id,
            module_id=target,
            acquisition_source=acquisition_source,
            interaction_locked=self._presentation_focus_state.interaction_locked,
        )
        self.presentation_module_owner_changed.emit(self._active_project_id, target)
        return True

    def _presentation_module_target(self) -> str:
        """Resolve one module presentation subject without borrowing route identity."""

        interaction = self._interaction_store.snapshot()
        for target in (
            interaction.camera_focus_target,
            interaction.selected_identity,
            self._presentation_module_id,
        ):
            module_id = str(target or "")
            if (
                module_id in self._module_nodes_by_id
                and self._module_owner_by_id.get(module_id) == self._active_project_id
            ):
                return module_id
        return ""

    def _interaction_identity_owner(self, identity: str) -> str:
        """Resolve one structural interaction identity to its project owner."""

        target = str(identity or "")
        if not target:
            return ""
        if target in self._project_internals_by_id:
            return target
        return str(self._module_owner_by_id.get(target, "") or "")

    def _reconcile_interaction_for_owner_transition(
        self,
        *,
        old_owner: str,
        new_owner: str,
        preserve_deep_context: bool,
    ) -> None:
        """Reconcile selection/focus without conflating camera LOD and route entry.

        Camera-driven L0 transitions intentionally keep latent module selection and
        focus so zooming back in can recover the same structural branch.  Explicit
        navigation to another project (or explicitly back to the world) removes
        stale deep context from the previous project instead.
        """

        previous_owner = str(old_owner or "")
        target_owner = str(new_owner or "")
        if preserve_deep_context:
            return

        interaction = self._interaction_store.snapshot()

        if previous_owner == target_owner:
            def _preserve_if_valid(identity: str, *, fallback: str) -> str:
                target = str(identity or "")
                if not target:
                    return ""
                identity_owner = self._interaction_identity_owner(target)
                if target_owner:
                    if target == target_owner or identity_owner == target_owner:
                        return target
                    return fallback
                # At an owner-free L0 refresh a latent project/module identity is
                # still valid structural context even though it is not materialized.
                if target in self._project_internals_by_id or identity_owner:
                    return target
                return ""

            selected = _preserve_if_valid(
                interaction.selected_identity,
                fallback=target_owner,
            )
            focused = _preserve_if_valid(
                interaction.camera_focus_target,
                fallback=target_owner,
            )
            hover = _preserve_if_valid(interaction.hover_identity, fallback="")
            reconciled = self._interaction_store.update(
                selected_identity=selected,
                hover_identity=hover,
                camera_focus_target=focused,
            )
            if reconciled is not interaction:
                self.interaction_snapshot_changed.emit(reconciled)
            return

        def _project_identity(identity: str) -> str:
            target = str(identity or "")
            if not target_owner:
                return ""
            if target == target_owner:
                return target
            if self._interaction_identity_owner(target) == target_owner:
                return target
            return target_owner

        selected = _project_identity(interaction.selected_identity)
        focused = _project_identity(interaction.camera_focus_target)
        hover = str(interaction.hover_identity or "")
        if not target_owner or self._interaction_identity_owner(hover) != target_owner:
            hover = ""

        reconciled = self._interaction_store.update(
            selected_identity=selected,
            hover_identity=hover,
            camera_focus_target=focused,
        )
        if reconciled is not interaction:
            self.interaction_snapshot_changed.emit(reconciled)

    def _set_presentation_project_owner(
        self,
        project_id: str,
        *,
        preserve_deep_context: bool = False,
        acquisition_source: PresentationFocusAcquisitionSource = (
            PresentationFocusAcquisitionSource.CAMERA_LENS
        ),
    ) -> bool:
        target = str(project_id or "")
        if target and target not in self._project_internals_by_id:
            return False
        if target == self._active_project_id:
            return False
        previous = self._active_project_id
        self._save_camera_for_scope(previous)
        self._internal_projection = self._project_internals_by_id.get(target)
        self._transient_internal_projection = None
        previous_module_owner = self._presentation_module_id
        next_module_owner = (
            previous_module_owner
            if self._module_owner_by_id.get(previous_module_owner) == target
            else ""
        )
        self._commit_presentation_focus(
            project_id=target,
            module_id=next_module_owner,
            acquisition_source=(
                acquisition_source
                if target
                else PresentationFocusAcquisitionSource.NONE
            ),
            interaction_locked=bool(
                target and self._presentation_focus_state.interaction_locked
            ),
        )
        self._reconcile_interaction_for_owner_transition(
            old_owner=previous,
            new_owner=target,
            preserve_deep_context=preserve_deep_context,
        )
        self._rebuild_modules(sync_visual=False)
        self._sync_runtime_micro_items()
        self.presentation_project_owner_changed.emit(target)
        if previous_module_owner and not self._presentation_module_id:
            self.presentation_module_owner_changed.emit(target, "")
        return True

    def _presentation_probe_points(self) -> tuple[QPointF, ...]:
        """Return bounded camera-lens probes without creating selection state."""

        center = QPointF(
            self.viewport_snapshot.center_x, self.viewport_snapshot.center_y
        )
        probe = self._presentation_probe_scene_pos
        if probe is None:
            return (center,)
        viewport_rect = _qrect_from_projection(self._viewport_scene_rect())
        if viewport_rect.contains(probe) and probe != center:
            return (QPointF(probe), center)
        return (center,)

    def _resolve_project_owner_from_viewport(self) -> str:
        interaction = self._interaction_store.snapshot()
        module_owner_by_id = getattr(self, "_module_owner_by_id", {})
        for identity in (interaction.camera_focus_target, interaction.selected_identity):
            if identity in self._project_internals_by_id:
                return str(identity)
            module_owner = module_owner_by_id.get(identity)
            if module_owner:
                return str(module_owner)

        points = self._presentation_probe_points()
        containing: list[tuple[int, float, float, str]] = []
        nearest: list[tuple[float, str]] = []
        center = points[-1]
        for project_id, item in self._items.items():
            rect = item.sceneBoundingRect()
            distance = (rect.center() - center).manhattanLength()
            nearest.append((distance, project_id))
            area = max(1.0, rect.width() * rect.height())
            for point_index, point in enumerate(points):
                if rect.contains(point):
                    containing.append(
                        (point_index, area, (rect.center() - point).manhattanLength(), project_id)
                    )
        if containing:
            containing.sort()
            return containing[0][3]
        # At L1+ the camera itself may establish a presentation owner.  A bounded
        # nearest-owner fallback keeps wheel zoom continuous without mutating route.
        if nearest and self.viewport_snapshot.zoom >= UNIFIED_L0_TO_L1_ENTER_ZOOM:
            distance, project_id = min(nearest)
            visible_radius = max(420.0, 900.0 / max(self.viewport_snapshot.zoom, 0.2))
            if distance <= visible_radius:
                return project_id
        return ""

    def _resolve_module_owner_from_viewport(self) -> str:
        """Resolve the module under the camera lens independently of route/selection."""

        if not self._active_project_id:
            return ""
        interaction = self._interaction_store.snapshot()
        for identity in (interaction.camera_focus_target, interaction.selected_identity):
            module_id = str(identity or "")
            if (
                module_id in self._module_nodes_by_id
                and self._module_owner_by_id.get(module_id) == self._active_project_id
            ):
                return module_id

        points = self._presentation_probe_points()
        center = points[-1]
        containing: list[tuple[int, float, float, str]] = []
        nearest: list[tuple[float, str, QPointF]] = []
        for module_id, item in self._module_items.items():
            if self._module_owner_by_id.get(module_id) != self._active_project_id:
                continue
            rect = item.sceneBoundingRect()
            distance = (rect.center() - center).manhattanLength()
            nearest.append((distance, module_id, rect.center()))
            area = max(1.0, rect.width() * rect.height())
            for point_index, point in enumerate(points):
                if rect.contains(point):
                    containing.append(
                        (point_index, area, (rect.center() - point).manhattanLength(), module_id)
                    )
        if containing:
            containing.sort()
            return containing[0][3]

        # Once the user is visibly close to project internals, the nearest module
        # may become the presentation subject without becoming selected.  This
        # prevents arbitrarily large L2 hulls when the camera has already zoomed
        # into one organelle's neighbourhood.
        if nearest and self.viewport_snapshot.zoom >= UNIFIED_L2_TO_L3_ENTER_ZOOM * 0.86:
            distance, module_id, module_center = min(nearest)
            viewport_rect = _qrect_from_projection(self._viewport_scene_rect())
            margin_x = viewport_rect.width() * 0.24
            margin_y = viewport_rect.height() * 0.24
            lens_neighbourhood = viewport_rect.adjusted(
                -margin_x, -margin_y, margin_x, margin_y
            )
            visible_radius = max(
                180.0,
                0.62 * min(viewport_rect.width(), viewport_rect.height()),
            )
            if lens_neighbourhood.contains(module_center) and distance <= visible_radius:
                return module_id
        return ""

    def _resolve_presentation_owner_for_view(self) -> None:
        # During an atomic hierarchy commit the requested presentation owner is the
        # authoritative input.  Parent-class Scene publication may synchronously
        # virtual-dispatch into visual-state refresh while the previous camera is
        # still installed; that stale L0 camera must not erase the requested owner.
        if getattr(self, "_unified_projection_commit_in_progress", False):
            return
        if self._presentation_focus_state.interaction_locked:
            return

        zoom = self.viewport_snapshot.zoom
        band = self._unified_semantic_band
        viewport_revision = self.viewport_snapshot.viewport_revision
        release_allowed = (
            viewport_revision != self._last_semantic_transition_viewport_revision
        )

        # Owner release is part of the same adjacent semantic state machine as the
        # visual band.  A deep branch must first unwind to its parent band before
        # the owner that makes that branch available is released.  Otherwise the
        # availability cap collapses L4/L3/L2 directly to L0 before the camera
        # revision gate can perform the required adjacent transition.
        reversing_deep_branch = bool(
            (
                band is UnifiedSemanticZoomBand.L4_NODE_DEBUG
                and zoom <= UNIFIED_L4_TO_L3_EXIT_ZOOM
            )
            or (
                band is UnifiedSemanticZoomBand.L3_MODULE_FOCUS
                and zoom <= UNIFIED_L3_TO_L2_EXIT_ZOOM
            )
        )
        reversing_project_internals = bool(
            band is UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS
            and zoom <= UNIFIED_L2_TO_L1_EXIT_ZOOM
        )

        if reversing_deep_branch:
            # Keep both project and module owners for L4 -> L3 and L3 -> L2.
            # The next camera revision may then release the module at L2.
            return

        if (
            band is UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW
            and zoom <= UNIFIED_L1_TO_L0_EXIT_ZOOM
        ):
            # L0 is owner-free.  This branch remains immediate so project removal
            # or another availability failure can still fail closed without waiting
            # for an artificial camera revision.
            self._set_presentation_module_owner("")
            self._set_presentation_project_owner(
                "",
                preserve_deep_context=True,
            )
            return

        if (
            band is UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY
            and zoom <= UNIFIED_L1_TO_L0_EXIT_ZOOM
            and release_allowed
        ):
            # A semantic transition and the owner release that enables the next
            # transition may not consume the same viewport revision.  Repeated
            # projection/materialization refreshes must leave L1 observable until
            # a subsequent real camera revision permits L1 -> L0.
            self._set_presentation_module_owner("")
            self._set_presentation_project_owner(
                "",
                preserve_deep_context=True,
            )
            return

        if not reversing_project_internals:
            target = self._resolve_project_owner_from_viewport()
            if target:
                self._set_presentation_project_owner(
                    target,
                    preserve_deep_context=True,
                )

        if not self._active_project_id:
            self._set_presentation_module_owner("")
            return

        if reversing_project_internals:
            # L2 must retain its project owner while stepping to L1.  Releasing
            # the module owner is also a state-machine step: if this revision has
            # just completed L3 -> L2, repeated refreshes may not consume that
            # release until the next real camera revision.
            if release_allowed:
                self._set_presentation_module_owner("")
            return

        # Authoring selection/focus is not presentation ownership.  L0/L1 may
        # preserve the user's selected module for later return, but those bands
        # never materialize a module presentation owner.  Without this boundary,
        # a second refresh in the same camera revision can reacquire the module
        # from selected_identity immediately after L2 -> L1 released it.
        if band in {
            UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW,
            UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY,
        }:
            self._set_presentation_module_owner("")
            return

        module_target = self._resolve_module_owner_from_viewport()
        if module_target:
            self._set_presentation_module_owner(module_target)
        elif zoom <= UNIFIED_L2_TO_L1_EXIT_ZOOM and release_allowed:
            self._set_presentation_module_owner("")

    def _partial_unified_projection_setter_retired(self, method_name: str) -> None:
        raise RuntimeError(
            f"{method_name} is retired for the default Unified Scene; "
            "submit one complete projection through set_unified_scene_projection()"
        )

    def set_world_scene_projection(self, projection: SpatialSceneProjection) -> None:
        del projection
        self._partial_unified_projection_setter_retired(
            "set_world_scene_projection"
        )

    def set_project_internal_scene_projection(
        self, projection: ProjectInternalSceneProjection | None
    ) -> None:
        del projection
        self._partial_unified_projection_setter_retired(
            "set_project_internal_scene_projection"
        )

    def set_navigation_scope(self, project_id: str = "") -> None:
        del project_id
        self._partial_unified_projection_setter_retired("set_navigation_scope")

    def _assert_unified_projection_state_consistent(self) -> None:
        projection = getattr(self, "_unified_projection", None)
        owner_id = str(getattr(self, "_active_project_id", "") or "")
        internal = getattr(self, "_internal_projection", None)
        transient = getattr(self, "_transient_internal_projection", None)

        if projection is None:
            if owner_id or internal is not None or transient is not None:
                raise RuntimeError(
                    "unified scene has project state without a unified projection"
                )
            return
        structural = getattr(self, "_structural_visual_projection", None)
        if structural is None or structural.source_scene_revision != projection.revision:
            raise RuntimeError(
                "unified scene structural visual projection is not atomically committed"
            )
        indexed = getattr(self, "_project_internals_by_id", {})
        if indexed != {item.project_id: item for item in projection.project_internals}:
            raise RuntimeError("owner-indexed project hierarchy is not atomically committed")
        expected = indexed.get(owner_id) if owner_id else None
        if internal != expected:
            raise RuntimeError("presentation owner projection mismatch")
        if transient is not None and transient.project_id != owner_id:
            raise RuntimeError(
                "transient unified project projection belongs to another project"
            )

    def _save_camera_for_scope(self, project_id: str) -> None:
        snapshot = self.viewport_snapshot
        if project_id:
            self._project_camera_snapshots[str(project_id)] = snapshot
        else:
            self._world_camera_snapshot = snapshot

    def _restore_camera_for_scope(self, project_id: str) -> None:
        if project_id:
            snapshot = self._project_camera_snapshots.get(project_id)
            if snapshot is None:
                item = self._items.get(project_id)
                node = self._project_nodes_by_id.get(project_id)
                center = (
                    item.sceneBoundingRect().center()
                    if item is not None
                    else (
                        QPointF(
                            node.structural_origin_x,
                            node.structural_origin_y,
                        )
                        if node is not None
                        else QPointF(0.0, 0.0)
                    )
                )
                # A newly selected project lands in the genuine L1 summary band.
                # The user reaches L2/L3/L4 by continuing to zoom; selection never
                # skips the project-summary layer by forcing an internal-scale camera.
                snapshot = self._viewport_store.update(
                    center_x=center.x(), center_y=center.y(), zoom=0.68
                )
            else:
                snapshot = self._viewport_store.update(
                    center_x=snapshot.center_x,
                    center_y=snapshot.center_y,
                    zoom=snapshot.zoom,
                )
        else:
            saved = self._world_camera_snapshot
            snapshot = self._viewport_store.update(
                center_x=saved.center_x,
                center_y=saved.center_y,
                zoom=saved.zoom,
            )
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("route")

    def _sync_structural_content_items(self) -> None:
        """Attach one transform-only structural origin to each live project item."""

        live_ids = set(self._items)
        for project_id in tuple(self._structural_content_items):
            project_item = self._items.get(project_id)
            content_item = self._structural_content_items.get(project_id)
            if (
                project_id not in live_ids
                or project_item is None
                or content_item is None
                or content_item.parentItem() is not project_item
            ):
                stale = self._structural_content_items.pop(project_id, None)
                if stale is not None:
                    stale.setParentItem(None)
                    if stale.scene() is self.scene():
                        self.scene().removeItem(stale)
                    stale.deleteLater()

        for project_id, project_item in self._items.items():
            node = self._project_nodes_by_id.get(project_id)
            if node is None:
                continue
            content_item = self._structural_content_items.get(project_id)
            if content_item is None:
                content_item = _SpatialStructuralContentItem(
                    project_id,
                    node.structural_origin_offset_x,
                    node.structural_origin_offset_y,
                    parent=project_item,
                )
                self._structural_content_items[project_id] = content_item
            else:
                if content_item.parentItem() is not project_item:
                    content_item.setParentItem(project_item)
                content_item.set_origin_offset(
                    node.structural_origin_offset_x,
                    node.structural_origin_offset_y,
                )

    def _structural_content_item(
        self, project_id: str
    ) -> _SpatialStructuralContentItem | None:
        return self._structural_content_items.get(str(project_id or ""))

    def _module_scene_rect_from_projection(
        self, node: SpatialModuleNodeProjection
    ) -> QRectF:
        """Map one structural-local module rect through the single origin transform."""

        module_id = node.source_view.identity.module_id
        project_id = self._module_owner_by_id.get(
            module_id, str(self._active_project_id or "")
        )
        local_rect = QRectF(node.anchor_x, node.anchor_y, node.width, node.height)
        content_item = self._structural_content_item(project_id)
        if content_item is not None:
            return content_item.mapRectToScene(local_rect)
        project_node = self._project_nodes_by_id.get(project_id)
        if project_node is None:
            return QRectF()
        return QRectF(
            project_node.structural_origin_x + node.anchor_x,
            project_node.structural_origin_y + node.anchor_y,
            node.width,
            node.height,
        )

    def _project_origin(self, project_id: str) -> QPointF:
        projection = self._projection
        if projection is None:
            return QPointF(0.0, 0.0)
        node = next(
            (item for item in projection.projects if item.identity.project_id == project_id),
            None,
        )
        if node is None:
            return QPointF(0.0, 0.0)
        return QPointF(node.structural_origin_x, node.structural_origin_y)

    def _display_internal_projection(self) -> ProjectInternalSceneProjection | None:
        self._assert_unified_projection_state_consistent()
        return self._transient_internal_projection or self._internal_projection

    def _sync_active_project_membrane_from_display_internal(self) -> None:
        """Keep the project membrane aligned with the effective module geometry.

        The immutable Unified projection remains the authoritative saved source.
        During a module drag preview, however, the effective editing projection is
        the transient ProjectInternalSceneProjection.  The membrane must enclose
        that same geometry or the Scene would visually claim that a module belongs
        to the project while drawing it outside the project boundary.

        This method updates only the presentation node/item.  It never mutates the
        Workspace layout, Blueprint, RuntimePlan, navigation route or source world
        projection.
        """

        project_id = str(self._active_project_id or "")
        world = self._projection
        if not project_id or world is None:
            return
        internal = self._display_internal_projection()
        if internal is None or internal.project_id != project_id:
            return
        adapted_world = spatial_scene_with_adaptive_project_organism(world, internal)
        node = next(
            (
                candidate
                for candidate in adapted_world.projects
                if candidate.identity.project_id == project_id
            ),
            None,
        )
        if node is None:
            return
        self._project_nodes_by_id[project_id] = node
        item = self._items.get(project_id)
        if item is not None:
            item.update_projection(node)
        structural_content_item = self._structural_content_item(project_id)
        if structural_content_item is not None:
            structural_content_item.set_origin_offset(
                node.structural_origin_offset_x,
                node.structural_origin_offset_y,
            )

    def _translated_internal_projection(
        self,
    ) -> ProjectInternalSceneProjection | None:
        """Compatibility name for the owner-local internal projection.

        Modules are real children of the project's transform-only structural-content
        item, so their authoritative coordinates remain structural-local.  Scene
        coordinates are obtained from the QGraphicsItem parent transform, never baked
        into a second position truth.
        """
        source = self._display_internal_projection()
        if source is None or source.project_id != self._active_project_id:
            return None
        return source

    def _semantic_display_policy(self):
        return unified_semantic_display_policy(self._unified_semantic_band)

    def _semantic_admission(
        self, category: SpatialSceneObjectCategory
    ) -> SpatialObjectAdmissionDecision:
        return self._semantic_display_policy().decision_for(category)

    def _focused_module_is_orchestrator(self) -> bool:
        target = self._presentation_module_target()
        node = self._module_nodes_by_id.get(target) if target else None
        if node is None:
            return False
        try:
            module_kind = ModuleKind(str(node.source_view.identity.module_kind))
        except (AttributeError, ValueError):
            return False
        return module_kind is ModuleKind.ORCHESTRATOR

    def _runtime_entity_is_module_relevant(
        self, projection: SpatialRuntimeEntityProjection
    ) -> bool:
        target = self._presentation_module_target()
        if not target:
            return False
        return str(projection.module_id or "") == target

    def _runtime_path_is_module_relevant(
        self, projection: SpatialRuntimePathProjection
    ) -> bool:
        target = self._presentation_module_target()
        node = self._module_nodes_by_id.get(target) if target else None
        if node is None:
            return False
        visual_id = node.visual_entity_id
        return visual_id in {
            str(projection.source_visual_entity_id or ""),
            str(projection.target_visual_entity_id or ""),
        }

    def _sync_semantic_object_admissions(self) -> None:
        """Apply one complete object-admission matrix after every Scene refresh."""

        policy = self._semantic_display_policy()
        target = self._presentation_module_target()

        project_decision = policy.decision_for(
            SpatialSceneObjectCategory.PROJECT_MEMBRANE
        )
        for project_id, item in self._items.items():
            visible = bool(
                project_decision.visible
                and (
                    policy.show_all_projects
                    or not self._active_project_id
                    or project_id == self._active_project_id
                )
            )
            _apply_spatial_object_admission(
                item,
                project_decision,
                visible=visible,
                detail_level=project_decision.detail_level,
                # _SpatialProjectItem owns the structural-content parent.  Its
                # QGraphicsItem opacity must remain 1.0 in every band or Qt will
                # multiply the opacity of all authoritative descendants.  The
                # membrane itself is de-emphasized locally inside paint().
                opacity=1.0,
            )

        for module_id, item in self._module_items.items():
            focused = bool(target and module_id == target)
            decision = policy.module_decision(focused=focused)
            _apply_spatial_object_admission(
                item,
                decision,
                opacity=decision.presentation_opacity,
            )

        for item in self._module_aggregate_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.MODULE_AGGREGATE),
            )
        for item in self._module_cluster_hull_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.MODULE_CLUSTER_HULL),
            )

        for module_id, item in self._module_local_ecology_items.items():
            decision = policy.ecology_decision()
            visible = bool(module_id == target)
            _apply_spatial_object_admission(item, decision, visible=visible)
            item.set_supporting_context(
                decision.role is SpatialPresentationRole.SUPPORTING
            )

        for item in self._l4_node_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.L4_NODE),
            )
        for item in self._l4_edge_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.L4_EDGE),
            )
        if self._l4_unavailable_item is not None:
            _apply_spatial_object_admission(
                self._l4_unavailable_item,
                policy.decision_for(
                    SpatialSceneObjectCategory.L4_UNAVAILABLE_DIAGNOSTIC
                ),
            )

        orchestrator_task_flow_visible = policy.task_flow_visible(
            focused_module_is_orchestrator=self._focused_module_is_orchestrator()
        )
        for item in self._task_flow_node_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.TASK_FLOW_NODE),
                visible=orchestrator_task_flow_visible,
            )
        for item in self._task_flow_edge_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.TASK_FLOW_EDGE),
                visible=orchestrator_task_flow_visible,
            )

        for item in self._editing_relation_items.values():
            category = (
                SpatialSceneObjectCategory.MODULE_MEMBERSHIP_RELATION
                if item.projection.relation_kind is SpatialRelationKind.MODULE_MEMBERSHIP
                else SpatialSceneObjectCategory.EDITING_RELATION
            )
            _apply_spatial_object_admission(item, policy.decision_for(category))
        for item in self._reference_endpoint_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(
                    SpatialSceneObjectCategory.WORLD_REFERENCE_ENDPOINT
                ),
            )
        for item in self._relation_diagnostic_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.RELATION_DIAGNOSTIC),
            )

        # L3 consumes its module-local ecology projection.  Project-wide runtime
        # micro/path/channel items are admitted only in L2 so they cannot recreate
        # the complete L2 surface behind the focused module.
        for item in self._runtime_micro_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.RUNTIME_MICRO_NODE),
            )
        for item in self._runtime_path_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.RUNTIME_PATH),
            )
        for item in self._runtime_topology_channel_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.RUNTIME_TOPOLOGY),
            )
        for item in self._runtime_trace_event_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.RUN_TRACE),
            )
        _apply_spatial_object_admission(
            self._trace_cursor_item,
            policy.decision_for(SpatialSceneObjectCategory.TRACE_CURSOR),
        )
        for item in self._diagnostic_path_items.values():
            _apply_spatial_object_admission(
                item,
                policy.decision_for(SpatialSceneObjectCategory.FAILURE_ORIGIN),
            )

    @staticmethod
    def _l4_projection_is_admissible(
        projection: L4ReadOnlyProjection | None,
    ) -> bool:
        return bool(
            projection is not None
            and projection.availability is L4ProjectionAvailability.AVAILABLE
            and projection.document_id
            and projection.nodes
            and projection.readonly
            and not projection.serialized
            and not projection.independent_selection_truth
            and not projection.independent_layout_persistence
            and not projection.blueprint_mutation_allowed
            and "NODE_ASSOCIATION_NOT_AVAILABLE"
            not in projection.diagnostic_codes
            and "BLUEPRINT_DOCUMENT_NOT_AVAILABLE"
            not in projection.diagnostic_codes
        )

    def _derive_unified_semantic_band(self) -> UnifiedSemanticZoomBand:
        module_target = self._presentation_module_target()
        zoom = self.viewport_snapshot.zoom
        viewport_width = max(1.0, float(self.viewport().width()))
        viewport_height = max(1.0, float(self.viewport().height()))

        project_dominance = 0.0
        project_item = self._items.get(self._active_project_id)
        if project_item is not None:
            rect = project_item.sceneBoundingRect()
            project_dominance = max(
                rect.width() * zoom / viewport_width,
                rect.height() * zoom / viewport_height,
            )

        module_dominance = 0.0
        module_item = self._module_items.get(module_target) if module_target else None
        # Semantic-depth admission belongs to the stable module presentation
        # owner, not to the potentially unbounded descendant node plane.  Once
        # L4 nodes became structural-content siblings, using their combined extent
        # here made a large Blueprint graph veto L4 -> L3 reverse travel.  Camera
        # framing and content extent still use the real L4 node bounds; only the
        # semantic owner-dominance signal remains module-scoped.
        if module_item is not None:
            rect = module_item.sceneBoundingRect()
            module_dominance = max(
                rect.width() * zoom / viewport_width,
                rect.height() * zoom / viewport_height,
            )
        elif module_target:
            node = self._module_nodes_by_id.get(module_target)
            if node is not None:
                rect = self._module_scene_rect_from_projection(node)
                module_dominance = max(
                    rect.width() * zoom / viewport_width,
                    rect.height() * zoom / viewport_height,
                )

        candidate = unified_semantic_zoom_band(
            zoom,
            self._unified_semantic_band,
            has_active_project=bool(
                self._active_project_id and self._internal_projection is not None
            ),
            has_active_module=bool(module_target),
            has_l4_projection=bool(
                module_target
                and self._l4_projection_is_admissible(
                    self._l4_projections_by_module_id.get(module_target)
                )
            ),
            project_screen_dominance=project_dominance,
            module_screen_dominance=module_dominance,
        )
        focus = self._presentation_focus_state
        if (
            focus.project_id
            and focus.project_acquired_viewport_revision
            == self.viewport_snapshot.viewport_revision
            and candidate in {
                UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
                UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
                UnifiedSemanticZoomBand.L4_NODE_DEBUG,
            }
        ):
            # A newly acquired camera/presentation owner exposes its true L1
            # summary first.  Projection refreshes in the same camera revision
            # cannot use screen dominance to skip that layer.
            return UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY
        return candidate

    def _update_unified_semantic_band(self) -> bool:
        next_band = self._derive_unified_semantic_band()
        if next_band is self._unified_semantic_band:
            return False

        band_order = (
            UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW,
            UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY,
            UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
            UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
            UnifiedSemanticZoomBand.L4_NODE_DEBUG,
        )
        current_index = band_order.index(self._unified_semantic_band)
        next_index = band_order.index(next_band)
        module_target = self._presentation_module_target()
        if not (self._active_project_id and self._internal_projection is not None):
            maximum_available_index = 1
        elif not module_target:
            maximum_available_index = 2
        elif not self._l4_projection_is_admissible(
            self._l4_projections_by_module_id.get(module_target)
        ):
            maximum_available_index = 3
        else:
            maximum_available_index = 4
        viewport_revision = self.viewport_snapshot.viewport_revision
        availability_forces_exit = current_index > maximum_available_index
        focus = self._presentation_focus_state
        owner_acquisition_forces_summary = bool(
            focus.project_id
            and focus.project_acquired_viewport_revision == viewport_revision
            and next_band is UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY
            and current_index > 1
        )
        if (
            viewport_revision == self._last_semantic_transition_viewport_revision
            and not availability_forces_exit
            and not owner_acquisition_forces_summary
        ):
            # Repeated projection/materialization refreshes in one camera revision
            # may not consume a second semantic boundary.  This is what makes L1
            # a real reachable layer instead of a transient frame between L0/L2.
            return False

        previous_policy = self._semantic_display_policy()
        self._unified_semantic_band = next_band
        self._last_semantic_transition_viewport_revision = viewport_revision
        next_policy = self._semantic_display_policy()
        if not self._semantic_lod_rebuild_active:
            self._semantic_lod_rebuild_active = True
            try:
                if (
                    previous_policy.materialize_modules
                    != next_policy.materialize_modules
                ):
                    self._rebuild_modules(sync_visual=False)
                else:
                    if (
                        previous_policy.show_module_relations
                        != next_policy.show_module_relations
                    ):
                        self._rebuild_editing_relations()
                    if (
                        previous_policy.show_runtime_paths
                        != next_policy.show_runtime_paths
                    ):
                        self._rebuild_runtime_paths()
            finally:
                self._semantic_lod_rebuild_active = False
        self._update_semantic_context_indicator()
        return True

    def _module_pinned_ids(self) -> tuple[str, ...]:
        interaction = self._interaction_store.snapshot()
        pinned = [
            interaction.selected_identity,
            interaction.camera_focus_target,
            self._presentation_module_id,
            self._portal_anchor_module_id,
        ]
        overlay = self._runtime_overlays.get(self._active_project_id)
        if overlay is not None:
            pinned.extend(
                entity.module_id
                for entity in overlay.entities
                if entity.module_id and entity.state in {
                    SpatialRuntimeState.ACTIVE,
                    SpatialRuntimeState.PAUSED,
                    SpatialRuntimeState.FAILED,
                    SpatialRuntimeState.STALE,
                    SpatialRuntimeState.REFUSED,
                    SpatialRuntimeState.INVALID,
                }
            )
        if self._failure_drilldown is not None:
            pinned.append(self._failure_drilldown.source_module_id)
        return tuple(
            dict.fromkeys(
                identity for identity in pinned if identity in self._module_nodes_by_id
            )
        )

    def _module_materialization_plan(self) -> SpatialMaterializationPlan:
        viewport = self._viewport_scene_rect()
        structural_content_item = self._structural_content_item(
            self._active_project_id
        )
        if structural_content_item is not None:
            viewport = _qrect_projection(
                structural_content_item.mapRectFromScene(
                    _qrect_from_projection(viewport)
                )
            )
        candidates = (
            SpatialCandidate(
                identity=module_id,
                x=node.anchor_x,
                y=node.anchor_y,
                width=node.width,
                height=node.height,
            )
            for module_id, node in self._module_nodes_by_id.items()
        )
        return build_spatial_materialization_plan(
            candidates,
            viewport_x=viewport.x,
            viewport_y=viewport.y,
            viewport_width=max(1.0, viewport.width),
            viewport_height=max(1.0, viewport.height),
            maximum_items=self._display_preferences.max_materialized_modules,
            pinned_ids=self._module_pinned_ids(),
            margin_ratio=self._display_preferences.culling_margin_ratio,
            max_aggregate_items=self._display_preferences.max_aggregate_items,
        )

    def _sync_module_cluster_hulls(self) -> None:
        show = bool(
            self._active_project_id
            and self._unified_semantic_band is UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS
        )
        groups: dict[str, list[SpatialModuleNodeProjection]] = {}
        if show:
            for node in self._module_nodes_by_id.values():
                sector = str(node.sector or "other")
                if sector in {"orchestrator", "central", "center"}:
                    continue
                groups.setdefault(sector, []).append(node)
        incoming = set(groups)
        for sector in tuple(self._module_cluster_hull_items):
            if sector not in incoming:
                item = self._module_cluster_hull_items.pop(sector)
                self.scene().removeItem(item)
                item.deleteLater()
        labels = {
            "perception": "感知簇 · Evidence / SceneState",
            "execution": "执行簇 · Capability / Controller",
            "resource": "资源簇 · Model / Profile",
            "result": "结果簇 · Result / Receipt",
            "recovery": "恢复簇 · Recovery / Failure",
            "other": "其他模块簇",
        }
        for sector, nodes in groups.items():
            left = min(node.anchor_x for node in nodes) - 34.0
            top = min(node.anchor_y for node in nodes) - 36.0
            right = max(node.anchor_x + node.width for node in nodes) + 34.0
            bottom = max(node.anchor_y + node.height for node in nodes) + 32.0
            rect = QRectF(left, top, max(1.0, right - left), max(1.0, bottom - top))
            label = labels.get(sector, f"{sector} 模块簇")
            item = self._module_cluster_hull_items.get(sector)
            structural_content_item = self._structural_content_item(
                self._active_project_id
            )
            if item is None:
                item = _SpatialModuleClusterHullItem(
                    sector, label, rect, parent=structural_content_item
                )
                self._module_cluster_hull_items[sector] = item
            else:
                if item.parentItem() is not structural_content_item:
                    item.setParentItem(structural_content_item)
                item.update_geometry(rect, label)

    def _sync_module_aggregate_items(
        self, plan: SpatialMaterializationPlan
    ) -> None:
        incoming_ids = {f"module:{item.aggregate_id}" for item in plan.aggregates}
        for aggregate_id in tuple(self._module_aggregate_items):
            if aggregate_id not in incoming_ids:
                item = self._module_aggregate_items.pop(aggregate_id)
                self.scene().removeItem(item)
                item.deleteLater()
        for aggregate in plan.aggregates:
            aggregate_id = f"module:{aggregate.aggregate_id}"
            item = self._module_aggregate_items.get(aggregate_id)
            structural_content_item = self._structural_content_item(
                self._active_project_id
            )
            if item is None:
                item = _SpatialAggregateItem(
                    aggregate_id, "聚合模块", aggregate.count, parent=structural_content_item
                )
                item.setZValue(2.5)
                self._module_aggregate_items[aggregate_id] = item
            elif item.parentItem() is not structural_content_item:
                item.setParentItem(structural_content_item)
            item.update_summary(
                "聚合模块",
                aggregate.count,
                aggregate.center_x,
                aggregate.center_y,
            )
            item.setVisible(True)

    def _refresh_spatial_materialization(self) -> None:
        if self._closed:
            return
        ProjectSemanticCanvas._refresh_project_materialization(self)
        if hasattr(self, "_structural_content_items"):
            self._sync_structural_content_items()
        if hasattr(self, "_module_items"):
            self._rebuild_modules(sync_visual=False)
        self._ensure_pan_extent(self.viewport_snapshot)
        self._sync_item_visual_state()
        self._refresh_navigation_hud()
        self.viewport().update()

    def _rebuild_modules(self, *, sync_visual: bool = True) -> None:
        self._sync_active_project_membrane_from_display_internal()
        projection = (
            self._translated_internal_projection()
            if self._semantic_display_policy().materialize_modules
            else None
        )
        self._module_nodes_by_id = {
            node.source_view.identity.module_id: node
            for node in (projection.modules if projection is not None else ())
        }
        plan = self._module_materialization_plan()
        incoming = {
            module_id: self._module_nodes_by_id[module_id]
            for module_id in plan.materialized_ids
            if module_id in self._module_nodes_by_id
        }
        for module_id in tuple(self._module_items):
            if module_id not in incoming:
                item = self._module_items.pop(module_id)
                self.scene().removeItem(item)
                item.deleteLater()
        active_overlay = self._runtime_overlays.get(self._active_project_id)
        structural_content_item = self._structural_content_item(
            self._active_project_id
        )
        if incoming and structural_content_item is None:
            incoming = {}
        for module_id, node in incoming.items():
            item = self._module_items.get(module_id)
            if item is None:
                item = _SpatialModuleItem(node, parent=structural_content_item)
                item.setZValue(3.0)
                item.selected_module.connect(self._select_module)
                item.activated_module.connect(self.module_activated)
                item.hovered_module.connect(self._hover_module)
                item.position_previewed.connect(self._preview_module_position)
                item.position_commit_requested.connect(self._commit_module_position)
                item.position_cancelled.connect(self._cancel_module_position)
                self._module_items[module_id] = item
            else:
                if item.parentItem() is not structural_content_item:
                    item.setParentItem(structural_content_item)
                item.update_projection(node)
            item.set_layout_authoring_enabled(
                self._module_layout_authoring_enabled and bool(self._active_project_id)
            )
            item.setVisible(
                self._unified_semantic_band
                in {
                    UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
                    UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
                    UnifiedSemanticZoomBand.L4_NODE_DEBUG,
                }
            )
            badge = self._module_status_badges.get(module_id)
            if badge is not None:
                item.set_status_badge(badge)
            item.set_runtime_entity(
                active_overlay.entity_for_module(module_id)
                if (self._runtime_paths_visible() and active_overlay is not None)
                else None
            )
        self._sync_module_aggregate_items(plan)
        self._sync_module_cluster_hulls()
        self._sync_module_local_ecology_items()
        self._sync_l4_projection_items()
        self._sync_live_orchestrator_and_task_flow()
        self._sync_fact_motion_contexts()
        self._last_module_materialization_plan = plan
        for project_id, item in self._items.items():
            item.setZValue(1.0 if project_id == self._active_project_id else 0.0)
            item.set_layout_authoring_enabled(
                self._layout_authoring_enabled and not self._active_project_id
            )
        self._rebuild_editing_relations()
        self._rebuild_runtime_paths()
        if sync_visual:
            self._sync_item_visual_state()
        self.setAccessibleDescription(
            f"统一空间，共 {self.source_project_count} 个项目、"
            f"{plan.source_count} 个当前项目模块；当前呈现 "
            f"{self.project_item_count} 个项目和 {len(plan.materialized_ids)} 个模块，"
            f"聚合 {len(plan.culled_ids)} 个模块；工作区关系 "
            f"{len(self._editing_relation_items)}，关系诊断 {len(self._relation_diagnostic_items)}，"
            f"未锚定运行节点 {len(self._runtime_micro_items)}。"
        )
        self._ensure_pan_extent(self.viewport_snapshot)
        self.viewport().update()

    def _sync_live_orchestrator_and_task_flow(self) -> None:
        project = (
            self._internal_projection.source_project
            if self._internal_projection is not None
            else None
        )
        live = self._live_orchestrator_projections.get(self._active_project_id)
        orchestrator_node = next(
            (
                node
                for node in self._module_nodes_by_id.values()
                if node.source_view.identity.module_kind == ModuleKind.ORCHESTRATOR.value
            ),
            None,
        )
        for module_id, item in self._module_items.items():
            item.set_live_orchestrator(
                live
                if orchestrator_node is not None
                and module_id == orchestrator_node.source_view.identity.module_id
                else None
            )

        selected_or_focused_module = self._presentation_module_target()
        show_preview = bool(
            project is not None
            and project.task_flow_preview is not None
            and orchestrator_node is not None
            and (
                self._unified_semantic_band
                is UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS
                or (
                    self._unified_semantic_band
                    is UnifiedSemanticZoomBand.L3_MODULE_FOCUS
                    and selected_or_focused_module
                    == orchestrator_node.source_view.identity.module_id
                )
            )
        )
        preview = project.task_flow_preview if show_preview and project is not None else None
        incoming_nodes = {item.node_id: item for item in (preview.nodes if preview else ())}
        for node_id in tuple(self._task_flow_node_items):
            if node_id not in incoming_nodes:
                item = self._task_flow_node_items.pop(node_id)
                self.scene().removeItem(item)
                item.deleteLater()
        highlighted = set(live.highlighted_task_flow_node_ids if live is not None else ())
        positions: dict[str, QPointF] = {}
        orchestrator_module_id = (
            orchestrator_node.source_view.identity.module_id
            if orchestrator_node is not None
            else ""
        )
        orchestrator_item = self._module_items.get(orchestrator_module_id)
        if preview is not None and preview.nodes and orchestrator_item is not None:
            min_x = min(item.x for item in preview.nodes)
            min_y = min(item.y for item in preview.nodes)
            base_x = orchestrator_node.width + 72.0
            base_y = -44.0
            for index, projection in enumerate(preview.nodes):
                item = self._task_flow_node_items.get(projection.node_id)
                if item is None:
                    item = _SpatialTaskFlowNodeItem(
                        projection, parent=orchestrator_item
                    )
                    item.selected_node.connect(self.task_flow_node_selected)
                    item.edit_requested.connect(self.task_flow_edit_requested)
                    self._task_flow_node_items[projection.node_id] = item
                else:
                    if item.parentItem() is not orchestrator_item:
                        item.setParentItem(orchestrator_item)
                    item.update_projection(projection)
                x = base_x + (projection.x - min_x) * 0.34
                y = base_y + (projection.y - min_y) * 0.28 + float(index % 2) * 8.0
                item.setPos(x, y)
                item.set_runtime_highlighted(projection.node_id in highlighted)
                positions[projection.node_id] = item.pos() + item.boundingRect().center()
        incoming_edges = {item.edge_id: item for item in (preview.edges if preview else ())}
        for edge_id in tuple(self._task_flow_edge_items):
            if edge_id not in incoming_edges:
                item = self._task_flow_edge_items.pop(edge_id)
                self.scene().removeItem(item)
        for edge_id, projection in incoming_edges.items():
            start = positions.get(projection.source_node_id)
            end = positions.get(projection.target_node_id)
            if start is None or end is None:
                continue
            item = self._task_flow_edge_items.get(edge_id)
            if item is None:
                item = _SpatialTaskFlowEdgeItem(
                    projection, parent=orchestrator_item
                )
                self._task_flow_edge_items[edge_id] = item
            else:
                if item.parentItem() is not orchestrator_item:
                    item.setParentItem(orchestrator_item)
                item.update_projection(projection)
            item.setLine(start.x(), start.y(), end.x(), end.y())
            item.set_runtime_highlighted(
                projection.source_node_id in highlighted
                and projection.target_node_id in highlighted
            )
        self._update_runtime_path_geometry()

    def set_l4_readonly_projections(self, projections) -> None:
        """Publish bounded immutable L4 projections without owning document state."""

        accepted: dict[str, L4ReadOnlyProjection] = {}
        for projection in tuple(projections or ()):
            if not isinstance(projection, L4ReadOnlyProjection):
                continue
            module_owner = str(
                self._module_owner_by_id.get(projection.module_id, "") or ""
            )
            if not module_owner:
                continue
            if projection.project_id != module_owner:
                continue
            accepted[projection.module_id] = projection
        if accepted == self._l4_projections_by_module_id:
            self._update_unified_semantic_band()
            self._sync_module_local_ecology_items()
            self._sync_l4_projection_items()
            return
        self._l4_projections_by_module_id = accepted
        # Projection availability is an input to L3→L4 semantic-band derivation.
        # Recompute immediately instead of waiting for another wheel or mouse event.
        self._update_unified_semantic_band()
        self._sync_module_local_ecology_items()
        self._sync_l4_projection_items()
        self.viewport().update()

    def _clear_l4_projection_items(self) -> None:
        for item in self._l4_node_items.values():
            item.setParentItem(None)
            self.scene().removeItem(item)
            item.deleteLater()
        self._l4_node_items.clear()
        for item in self._l4_edge_items.values():
            item.setParentItem(None)
            self.scene().removeItem(item)
        self._l4_edge_items.clear()
        if self._l4_unavailable_item is not None:
            self._l4_unavailable_item.setParentItem(None)
            self.scene().removeItem(self._l4_unavailable_item)
            self._l4_unavailable_item.deleteLater()
            self._l4_unavailable_item = None

    def _l4_structural_local_node_pos(
        self,
        module_id: str,
        node_projection: L4NodeProjection,
    ) -> QPointF:
        """Map one document-global Blueprint node into project structural space.

        ``BlueprintV2Node.position`` remains the canonical coordinate used by the
        existing GraphCanvas.  It is *not* a module-local coordinate.  The single
        continuous Scene therefore composes that document coordinate with the
        module's saved structural anchor exactly once:

            project structural origin + module anchor + document graph position

        The structural-content item supplies the project-origin transform.  This
        helper returns only the structural-local tail of that chain and is the one
        authority used by L4 nodes, edges, content extent and camera framing.
        """

        module = self._module_nodes_by_id.get(str(module_id or ""))
        if module is None:
            return QPointF()
        return QPointF(
            float(module.anchor_x) + float(node_projection.x),
            float(module.anchor_y) + float(node_projection.y),
        )

    def _l4_structural_local_rect(
        self,
        module_id: str,
        projection: L4ReadOnlyProjection | None,
    ) -> QRectF:
        if not self._l4_projection_is_admissible(projection):
            return QRectF()
        rect = QRectF()
        for node_projection in projection.nodes:
            position = self._l4_structural_local_node_pos(
                module_id, node_projection
            )
            candidate = QRectF(
                position.x(),
                position.y(),
                _SpatialL4NodeItem._RECT.width(),
                _SpatialL4NodeItem._RECT.height(),
            )
            rect = candidate if rect.isNull() else rect.united(candidate)
        return rect

    def _l4_scene_rect(
        self,
        module_id: str,
        projection: L4ReadOnlyProjection | None = None,
    ) -> QRectF:
        target = str(module_id or "")
        if projection is None:
            projection = self._l4_projections_by_module_id.get(target)
        local_rect = self._l4_structural_local_rect(target, projection)
        if local_rect.isNull():
            return QRectF()
        project_id = str(self._module_owner_by_id.get(target, "") or "")
        structural_content = self._structural_content_item(project_id)
        if structural_content is None:
            return QRectF()
        return structural_content.mapRectToScene(local_rect)

    def _sync_l4_projection_items(self) -> None:
        active = self._unified_semantic_band is UnifiedSemanticZoomBand.L4_NODE_DEBUG
        target = self._presentation_module_target()
        projection = self._l4_projections_by_module_id.get(target) if target else None
        node_anchor = self._module_nodes_by_id.get(target) if target else None
        module_item = self._module_items.get(target) if target else None
        project_id = str(self._module_owner_by_id.get(target, "") or "")
        structural_content_item = self._structural_content_item(project_id)
        admissible = self._l4_projection_is_admissible(projection)
        unavailable_at_l3 = bool(
            projection is not None
            and not admissible
            and self._unified_semantic_band
            is UnifiedSemanticZoomBand.L3_MODULE_FOCUS
        )
        if (
            projection is None
            or node_anchor is None
            or module_item is None
            or structural_content_item is None
            or (not active and not unavailable_at_l3)
        ):
            self._clear_l4_projection_items()
            self._l4_signature = ()
            return

        signature = (
            projection.module_id,
            projection.document_id,
            projection.run_id,
            tuple((item.node_id, item.runtime_state) for item in projection.nodes),
            tuple((item.edge_id, item.runtime_state) for item in projection.edges),
            projection.diagnostic_codes,
        )
        if signature != self._l4_signature:
            self._l4_signature = signature
            self._l4_layout_revision += 1

        if not admissible:
            for item in self._l4_node_items.values():
                item.setParentItem(None)
                self.scene().removeItem(item)
                item.deleteLater()
            self._l4_node_items.clear()
            for item in self._l4_edge_items.values():
                item.setParentItem(None)
                self.scene().removeItem(item)
            self._l4_edge_items.clear()
            if self._l4_unavailable_item is None:
                self._l4_unavailable_item = _SpatialL4UnavailableItem(
                    target, projection.diagnostic_codes, parent=module_item
                )
            else:
                if self._l4_unavailable_item.parentItem() is not module_item:
                    self._l4_unavailable_item.setParentItem(module_item)
                self._l4_unavailable_item.update_diagnostics(projection.diagnostic_codes)
            self._l4_unavailable_item.setPos(
                max(132.0, node_anchor.width - 138.0),
                34.0,
            )
            return
        if self._l4_unavailable_item is not None:
            self._l4_unavailable_item.setParentItem(None)
            self.scene().removeItem(self._l4_unavailable_item)
            self._l4_unavailable_item.deleteLater()
            self._l4_unavailable_item = None

        # L4 is not a thumbnail or a second layout surface. Blueprint node
        # coordinates remain document-global GraphCanvas coordinates. They are
        # mapped into the one project structural coordinate system by adding the
        # saved module anchor exactly once. The visual module shell is a supporting
        # sibling only; it must not own, clip, frame or reinterpret L4 geometry.
        positions: dict[str, QPointF] = {}
        incoming_nodes: set[str] = set()
        for node_projection in projection.nodes:
            key = f"{target}:{node_projection.node_id}"
            incoming_nodes.add(key)
            item = self._l4_node_items.get(key)
            if item is None:
                item = _SpatialL4NodeItem(
                    target,
                    node_projection,
                    parent=structural_content_item,
                )
                item.selected_node.connect(self.l4_node_selected)
                item.edit_requested.connect(self.l4_edit_requested)
                self._l4_node_items[key] = item
            else:
                if item.parentItem() is not structural_content_item:
                    item.setParentItem(structural_content_item)
                item.update_projection(node_projection)
            item.setPos(
                self._l4_structural_local_node_pos(target, node_projection)
            )
            positions[node_projection.node_id] = item.pos() + item.boundingRect().center()
        for key in tuple(self._l4_node_items):
            if key not in incoming_nodes:
                item = self._l4_node_items.pop(key)
                item.setParentItem(None)
                self.scene().removeItem(item)
                item.deleteLater()

        incoming_edges: set[str] = set()
        for edge_projection in projection.edges:
            start = positions.get(edge_projection.source_node_id)
            end = positions.get(edge_projection.target_node_id)
            if start is None or end is None:
                continue
            key = f"{target}:{edge_projection.edge_id}"
            incoming_edges.add(key)
            item = self._l4_edge_items.get(key)
            if item is None:
                item = _SpatialL4EdgeItem(
                    target,
                    edge_projection,
                    parent=structural_content_item,
                )
                self._l4_edge_items[key] = item
            else:
                if item.parentItem() is not structural_content_item:
                    item.setParentItem(structural_content_item)
                item.update_projection(edge_projection)
            item.setLine(start.x(), start.y(), end.x(), end.y())
        for key in tuple(self._l4_edge_items):
            if key not in incoming_edges:
                item = self._l4_edge_items.pop(key)
                item.setParentItem(None)
                self.scene().removeItem(item)

    def _sync_module_local_ecology_items(self) -> None:
        # The compact ecology panel belongs to L3 only.  L4 exposes the module's
        # canonical node plane directly on the same large Scene, so retaining the
        # 520x308 L3 card as supporting context would turn L4 back into a thumbnail
        # embedded in a panel.  The lightweight module shell already preserves the
        # required identity and spatial context at L4.
        deep_focus = (
            self._unified_semantic_band
            is UnifiedSemanticZoomBand.L3_MODULE_FOCUS
        )
        target = self._presentation_module_target()
        incoming: dict[str, tuple[ModuleLocalEcologyProjection, SpatialModuleNodeProjection]] = {}
        if deep_focus and target:
            node = self._module_nodes_by_id.get(target)
            if node is not None:
                # Pending overlays have already passed revision validation and are the
                # next authoritative Scene fact while the coalescing timer waits.
                # L3 must therefore consume the effective overlay instead of the last
                # committed dictionary, otherwise entering/switching runs can briefly
                # build a stale or empty local ecology projection.
                overlay = self._effective_runtime_overlay(self._active_project_id)
                ecology = build_module_local_ecology_projection(node.source_view, overlay)
                incoming[target] = (ecology, node)
                module_item = self._module_items.get(target)
                if module_item is not None:
                    module_item.set_local_ecology(ecology)
        for module_id, module_item in self._module_items.items():
            if module_id not in incoming:
                module_item.set_local_ecology(None)

        signature = tuple(
            (
                module_id,
                ecology.run_id,
                tuple(item.source_identity for item in ecology.runtime_entities),
                tuple(item.path_id for item in ecology.runtime_paths),
                tuple(item.source_identity for item in ecology.references),
                ecology.diagnostic_codes,
            )
            for module_id, (ecology, _node) in sorted(incoming.items())
        )
        if signature != self._module_local_ecology_signature:
            self._module_local_ecology_signature = signature
            self._module_local_ecology_layout_revision += 1

        for module_id in tuple(self._module_local_ecology_items):
            if module_id not in incoming:
                item = self._module_local_ecology_items.pop(module_id)
                item.setParentItem(None)
                self.scene().removeItem(item)
                item.deleteLater()
        for module_id, (ecology, node) in incoming.items():
            module_item = self._module_items.get(module_id)
            if module_item is None:
                continue
            item = self._module_local_ecology_items.get(module_id)
            if item is None:
                item = _SpatialModuleLocalEcologyItem(ecology, parent=module_item)
                item.local_fact_selected.connect(
                    lambda kind, identity, module_id=module_id: self._on_l3_local_fact_selected(
                        module_id, kind, identity
                    )
                )
                item.portal_requested.connect(self.module_editor_requested)
                self._module_local_ecology_items[module_id] = item
            else:
                if item.parentItem() is not module_item:
                    item.setParentItem(module_item)
                item.update_projection(ecology)
            # L3 is owned by the selected organelle.  Its geometry therefore lives
            # in module-local coordinates and follows every preview/commit without
            # masquerading as a project-level annotation.
            item.setPos(node.width * 0.5, node.height * 0.5)
            item.set_supporting_context(
                self._unified_semantic_band is UnifiedSemanticZoomBand.L4_NODE_DEBUG
            )

    def _on_l3_local_fact_selected(
        self, module_id: str, selection_kind: str, selection_id: str
    ) -> None:
        if selection_kind == "module":
            self._select_module(module_id)
            self.module_selected.emit(module_id)
            return
        if selection_kind in {"entity", "path", "trace_event", "topology_channel"}:
            self.runtime_fact_selected.emit(selection_kind, selection_id)
            return
        self._select_module(module_id)
        self.module_selected.emit(module_id)

    def _sync_world_relation_markers(self) -> None:
        world = self._projection
        endpoints = {
            item.visual_entity_id: item
            for item in (world.reference_endpoints if world is not None else ())
        }
        for visual_id in tuple(self._reference_endpoint_items):
            if visual_id not in endpoints:
                item = self._reference_endpoint_items.pop(visual_id)
                self.scene().removeItem(item)
                item.deleteLater()
        for visual_id, projection in endpoints.items():
            item = self._reference_endpoint_items.get(visual_id)
            if item is None:
                item = _SpatialReferenceEndpointItem(projection)
                self.scene().addItem(item)
                self._reference_endpoint_items[visual_id] = item
            else:
                item.update_projection(projection)

        diagnostics = {
            item.diagnostic_id: item
            for item in (world.relation_diagnostics if world is not None else ())
        }
        for diagnostic_id in tuple(self._relation_diagnostic_items):
            if diagnostic_id not in diagnostics:
                item = self._relation_diagnostic_items.pop(diagnostic_id)
                self.scene().removeItem(item)
                item.deleteLater()
        centers = {
            f"spatial:project:{project_id}": item.sceneBoundingRect().center()
            for project_id, item in self._items.items()
        }
        for index, (diagnostic_id, projection) in enumerate(sorted(diagnostics.items())):
            item = self._relation_diagnostic_items.get(diagnostic_id)
            if item is None:
                item = _SpatialRelationDiagnosticItem(projection)
                self.scene().addItem(item)
                self._relation_diagnostic_items[diagnostic_id] = item
            origin = centers.get(projection.source_visual_entity_id, QPointF(24.0, 24.0))
            item.setPos(origin.x() + 116.0, origin.y() - 72.0 + float(index % 4) * 20.0)

    def _sync_runtime_micro_items(self) -> None:
        overlay = self._runtime_overlays.get(self._active_project_id)
        incoming = {
            item.visual_entity_id: item
            for item in (overlay.runtime_micro_entities if overlay is not None else ())
        }
        for visual_id in tuple(self._runtime_micro_items):
            if visual_id not in incoming:
                item = self._runtime_micro_items.pop(visual_id)
                item.setParentItem(None)
                self.scene().removeItem(item)
                item.deleteLater()
        project_item = self._items.get(self._active_project_id)
        structural_content_item = self._structural_content_item(
            self._active_project_id
        )
        origin_scene = (
            project_item.sceneBoundingRect().center()
            if project_item is not None else QPointF(0.0, 0.0)
        )
        origin = (
            structural_content_item.mapFromScene(origin_scene)
            if structural_content_item is not None
            else origin_scene
        )
        for index, (visual_id, projection) in enumerate(sorted(incoming.items())):
            item = self._runtime_micro_items.get(visual_id)
            if item is None:
                item = _SpatialRuntimeMicroNodeItem(projection)
                self.scene().addItem(item)
                self._runtime_micro_items[visual_id] = item
            else:
                item.update_projection(projection)
            if item.parentItem() is not structural_content_item:
                item.setParentItem(structural_content_item)
            column = index % 4
            row = index // 4
            item.setPos(origin.x() - 150.0 + column * 100.0, origin.y() + 150.0 + row * 48.0)
            item.setVisible(
                self._semantic_display_policy().show_runtime_paths
                and self._same_space_mode_projection.show_runtime_paths
            )

    def _projection_node_centers(self) -> dict[str, QPointF]:
        centers: dict[str, QPointF] = {
            f"spatial:project:{project_id}": item.sceneBoundingRect().center()
            for project_id, item in self._items.items()
        }
        for module_id, item in self._module_items.items():
            node = self._module_nodes_by_id.get(module_id)
            if node is not None:
                centers[node.visual_entity_id] = item.sceneBoundingRect().center()
        centers.update(
            {visual_id: item.sceneBoundingRect().center()
             for visual_id, item in self._reference_endpoint_items.items()}
        )
        centers.update(
            {visual_id: item.sceneBoundingRect().center()
             for visual_id, item in self._runtime_micro_items.items()}
        )
        centers.update(
            {f"spatial:task_flow:{node_id}": item.sceneBoundingRect().center()
             for node_id, item in self._task_flow_node_items.items()}
        )
        return centers

    def _content_scene_rect(self) -> SpatialRectProjection:
        # Project membranes are derived from complete authoritative project-local
        # structural bounds.  Child module items must not be reinterpreted as world
        # coordinates here; the parent transform already places them in the Scene.
        base = ProjectSemanticCanvas._content_scene_rect(self)
        module_items = getattr(self, "_module_items", {})
        rects = [item.sceneBoundingRect() for item in module_items.values()]
        rects.extend(
            item.sceneBoundingRect()
            for item in getattr(self, "_l4_node_items", {}).values()
        )
        rects.extend(
            item.sceneBoundingRect()
            for item in getattr(self, "_l4_edge_items", {}).values()
        )
        if not rects:
            return base
        left = min(base.x, *(rect.left() for rect in rects))
        top = min(base.y, *(rect.top() for rect in rects))
        right = max(base.x + base.width, *(rect.right() for rect in rects))
        bottom = max(base.y + base.height, *(rect.bottom() for rect in rects))
        return SpatialRectProjection(left, top, right - left, bottom - top)

    def _rebuild_editing_relations(self) -> None:
        show_editing = self._same_space_mode_projection.show_editing_relations
        internal = (
            self._translated_internal_projection()
            if (self._semantic_display_policy().show_module_relations and show_editing)
            else None
        )
        world_relations = (
            self._projection.editing_relations
            if (show_editing and self._projection is not None)
            else ()
        )
        centers = self._projection_node_centers()
        available = set(centers)
        relations = [
            item
            for item in (
                *world_relations,
                *(internal.editing_relations if internal is not None else ()),
            )
            if item.source_visual_entity_id in available
            and item.target_visual_entity_id in available
        ]
        interaction = self._interaction_store.snapshot()
        emphasized = {
            f"spatial:module:{identity}"
            for identity in (
                interaction.selected_identity,
                interaction.camera_focus_target,
            )
            if identity
        }
        relations.sort(
            key=lambda item: (
                0
                if item.source_visual_entity_id in emphasized
                or item.target_visual_entity_id in emphasized
                else 1,
                item.relation_id,
            )
        )
        incoming = {
            item.relation_id: item
            for item in relations[: self._display_preferences.max_editing_relations]
        }
        for relation_id in tuple(self._editing_relation_items):
            if relation_id not in incoming:
                item = self._editing_relation_items.pop(relation_id)
                item.setParentItem(None)
                self.scene().removeItem(item)
        structural_content_item = self._structural_content_item(
            self._active_project_id
        )
        for relation_id, projection_item in incoming.items():
            line = self._editing_relation_items.get(relation_id)
            if line is None:
                line = _SpatialEditingRelationLineItem(projection_item)
                self.scene().addItem(line)
                self._editing_relation_items[relation_id] = line
            else:
                line.set_projection(projection_item)
            membership = projection_item.relation_kind is SpatialRelationKind.MODULE_MEMBERSHIP
            desired_parent = structural_content_item if membership else None
            if line.parentItem() is not desired_parent:
                line.setParentItem(desired_parent)
        for relation_id, line in self._editing_relation_items.items():
            relation = incoming.get(relation_id)
            if relation is None:
                continue
            source = centers.get(relation.source_visual_entity_id)
            target = centers.get(relation.target_visual_entity_id)
            if source is not None and target is not None:
                parent_item = line.parentItem()
                if parent_item is not None:
                    source = parent_item.mapFromScene(source)
                    target = parent_item.mapFromScene(target)
                line.setLine(source.x(), source.y(), target.x(), target.y())
        self._sync_relation_visual_state()

    def _sync_relation_visual_state(self) -> None:
        interaction = self._interaction_store.snapshot()
        selected = str(interaction.selected_identity or "")
        focused = str(interaction.camera_focus_target or "")
        emphasized_ids = set()
        for identity in (selected, focused):
            if not identity:
                continue
            emphasized_ids.add(f"spatial:module:{identity}")
            emphasized_ids.add(f"spatial:project:{identity}")
        for item in self._editing_relation_items.values():
            relation = item.projection
            is_emphasized = (
                relation.source_visual_entity_id in emphasized_ids
                or relation.target_visual_entity_id in emphasized_ids
            )
            item.set_emphasized(is_emphasized)
            membership = str(getattr(relation.relation_kind, "value", relation.relation_kind)) == "MODULE_MEMBERSHIP"
            context_scale = 1.0
            if membership and not is_emphasized:
                if self._unified_semantic_band is UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS:
                    context_scale = 0.48
                elif self._unified_semantic_band is UnifiedSemanticZoomBand.L3_MODULE_FOCUS:
                    # L3 changes the spatial subject from the project nucleus to the
                    # selected organelle.  Unrelated project-membership rays remain
                    # available as faint context but cannot dominate local ecology.
                    context_scale = 0.14
            item.set_context_scale(context_scale)

    def _preview_module_position(self, module_id: str, x: float, y: float) -> None:
        source = self._internal_projection
        if not self._module_layout_authoring_enabled or source is None:
            return
        if (
            self._module_owner_by_id.get(module_id) != source.project_id
            or source.project_id != self._active_project_id
        ):
            return
        if not self._presentation_focus_state.interaction_locked:
            self._module_drag_focus_locked = self._lock_presentation_focus(
                project_id=source.project_id,
                module_id=module_id,
                acquisition_source=PresentationFocusAcquisitionSource.DRAG,
            )
        try:
            self._transient_internal_projection = project_internal_scene_with_module_position(
                source,
                module_id,
                x=float(x),
                y=float(y),
            )
        except KeyError:
            return
        # Rebuild from the effective transient projection so every presentation
        # object that claims ownership by the moved module follows the same
        # geometry: module body, local ecology/L4 children, relation endpoints,
        # cluster hulls and the enclosing project membrane.
        self._rebuild_modules(sync_visual=False)
        self._sync_item_visual_state()
        self._refresh_navigation_hud()

    def _commit_module_position(self, module_id: str, x: float, y: float) -> None:
        source = self._internal_projection
        focus = self._presentation_focus_state
        if (
            not self._module_layout_authoring_enabled
            or source is None
            or not focus.project_id
            or focus.project_id != source.project_id
            or focus.module_id != module_id
            or self._module_owner_by_id.get(module_id) != focus.project_id
        ):
            self.cancel_module_layout_preview()
            if self._module_drag_focus_locked:
                self._module_drag_focus_locked = False
                self._unlock_presentation_focus()
            return
        try:
            self.module_position_commit_requested.emit(
                focus.project_id,
                focus.module_id,
                float(x),
                float(y),
            )
            if self._transient_internal_projection is not None:
                self.cancel_module_layout_preview()
        finally:
            if self._module_drag_focus_locked:
                self._module_drag_focus_locked = False
                self._unlock_presentation_focus()

    def _cancel_module_position(self, module_id: str) -> None:
        del module_id
        self.cancel_module_layout_preview()
        if self._module_drag_focus_locked:
            self._module_drag_focus_locked = False
            self._unlock_presentation_focus()

    def cancel_module_layout_preview(self) -> None:
        self._transient_internal_projection = None
        self._rebuild_modules()

    def set_layout_authoring_permissions(
        self,
        *,
        workspace_enabled: bool,
        module_enabled: bool,
    ) -> None:
        self._layout_authoring_enabled = bool(workspace_enabled)
        self._module_layout_authoring_enabled = bool(module_enabled)
        for item in self._items.values():
            item.set_layout_authoring_enabled(
                self._layout_authoring_enabled and not self._active_project_id
            )
        for item in self._module_items.values():
            item.set_layout_authoring_enabled(
                self._module_layout_authoring_enabled and bool(self._active_project_id)
            )

    def set_layout_authoring_enabled(self, enabled: bool) -> None:
        # Compatibility entry for historical direct callers.  Product composition
        # uses the domain-specific permission method above.
        self.set_layout_authoring_permissions(
            workspace_enabled=enabled,
            module_enabled=enabled,
        )

    def set_module_status_overlay(
        self, snapshot: SpatialModuleStatusOverlaySnapshot
    ) -> None:
        if snapshot.project_id != self._active_project_id:
            return
        self._pending_module_status = snapshot
        if self.isVisible() and not self._closed and not self._status_timer.isActive():
            self._status_timer.start()

    def _apply_pending_status(self) -> None:
        ProjectSemanticCanvas._apply_pending_status(self)
        snapshot = self._pending_module_status
        self._pending_module_status = None
        if snapshot is None or snapshot.project_id != self._active_project_id:
            return
        by_id = {item.module_id: item.badge for item in snapshot.modules}
        self._module_status_badges = dict(by_id)
        for module_id, item in self._module_items.items():
            badge = by_id.get(module_id)
            if badge is not None:
                item.set_status_badge(badge)
        self.viewport().update()

    @staticmethod
    def _failure_drilldown_matches_overlay(
        snapshot: FailureEvidenceDrilldownSnapshot | None,
        overlay: SpatialRuntimeOverlaySnapshot | None,
    ) -> bool:
        return bool(
            snapshot is not None
            and snapshot.accepted
            and overlay is not None
            and snapshot.project_id == overlay.project_id
            and snapshot.run_id == overlay.run_id
            and snapshot.view_revision == overlay.view_revision
            and snapshot.trace_revision == overlay.trace_revision
            and snapshot.topology_revision == overlay.topology_revision
        )

    def _on_effective_runtime_overlays_changed(self) -> None:
        # Keep the existing Scene-native L3 item synchronized with the same effective
        # pending/committed overlay used by other dependent projections.  This updates
        # the item's projection in place and does not remount it or wait for the
        # coalescing timer.
        self._sync_module_local_ecology_items()
        self._sync_l4_projection_items()

        snapshot = self._failure_drilldown
        if snapshot is None:
            return
        overlay = self._effective_runtime_overlay(self._active_project_id)
        if not self._failure_drilldown_matches_overlay(snapshot, overlay):
            self._failure_drilldown = None
            self._clear_scene_diagnostic_paths()
            self._apply_failure_path_styles()
            self.viewport().update()

    def _apply_pending_runtime_overlays(self) -> None:
        ProjectSemanticCanvas._apply_pending_runtime_overlays(self)
        self._on_effective_runtime_overlays_changed()
        self._sync_runtime_entities_for_mode()
        self._sync_runtime_micro_items()
        self._sync_module_local_ecology_items()
        self._rebuild_runtime_paths()
        self._sync_fact_motion_contexts()
        self._sync_runtime_animation_timer()
        self.viewport().update()

    def set_runtime_overlay(self, snapshot: SpatialRuntimeOverlaySnapshot | None) -> None:
        by_project = self._effective_runtime_overlays()
        if snapshot is None:
            by_project.pop(self._active_project_id, None)
        elif snapshot.accepted:
            by_project[snapshot.project_id] = snapshot
        self.set_runtime_overlays(by_project.values())

    def clear_runtime_overlay(self) -> None:
        self.set_runtime_overlay(None)

    def set_failure_drilldown(
        self, snapshot: FailureEvidenceDrilldownSnapshot | None
    ) -> None:
        overlay = self._effective_runtime_overlay(self._active_project_id)
        if snapshot is not None and (
            snapshot.project_id != self._active_project_id
            or not self._failure_drilldown_matches_overlay(snapshot, overlay)
        ):
            snapshot = None
        self._failure_drilldown = snapshot
        if snapshot is not None and snapshot.accepted:
            self._focus_scene_diagnostic(snapshot)
        # Focusing a diagnostic may refresh module presentation.  Apply the
        # failure style afterwards so the currently authoritative runtime path
        # items receive BLOCKED_DOWNSTREAM / FAILURE state exactly once.
        self._apply_failure_path_styles()
        self._rebuild_scene_diagnostic_paths()
        self.viewport().update()
        self._refresh_navigation_hud()

    def clear_failure_drilldown(self) -> None:
        self.set_failure_drilldown(None)

    def _clear_scene_diagnostic_paths(self) -> None:
        if not hasattr(self, "_diagnostic_path_items"):
            return
        for item in tuple(self._diagnostic_path_items.values()):
            self.scene().removeItem(item)
        self._diagnostic_path_items.clear()

    def _rebuild_scene_diagnostic_paths(self) -> None:
        snapshot = self._failure_drilldown
        incoming = {
            item.path_id: item
            for item in (
                snapshot.diagnostic_paths
                if snapshot is not None and snapshot.accepted
                else ()
            )
            if item.mapped
        }
        for path_id in tuple(self._diagnostic_path_items):
            if path_id not in incoming:
                item = self._diagnostic_path_items.pop(path_id)
                self.scene().removeItem(item)
        for path_id, projection in incoming.items():
            item = self._diagnostic_path_items.get(path_id)
            if item is None:
                item = _SpatialDiagnosticPathLineItem(projection)
                self.scene().addItem(item)
                self._diagnostic_path_items[path_id] = item
            else:
                item.set_projection(projection)
        self._update_scene_diagnostic_path_geometry()

    def _update_scene_diagnostic_path_geometry(self) -> None:
        if not hasattr(self, "_diagnostic_path_items"):
            return
        centers = self._projection_node_centers()
        for item in self._diagnostic_path_items.values():
            source = centers.get(item.projection.source_visual_entity_id)
            target = centers.get(item.projection.target_visual_entity_id)
            if source is None or target is None:
                item.hide()
                continue
            item.setLine(source.x(), source.y(), target.x(), target.y())
            item.show()

    def _focus_scene_diagnostic(
        self, snapshot: FailureEvidenceDrilldownSnapshot
    ) -> None:
        candidates = snapshot.focus_visual_entity_ids or (
            snapshot.selected_visual_entity_id,
        )
        for visual_id in candidates:
            if visual_id.startswith("spatial:module:"):
                module_id = visual_id[len("spatial:module:") :]
                if module_id in self._module_nodes_by_id:
                    # Failure drilldown is a causal-path operation.  Preserve the
                    # current semantic depth so project-wide runtime/failure paths
                    # remain visible; explicit activation or ordinary module focus
                    # is still the operation that enters L3.
                    self.select_module_identity(module_id, focus=False)
                    interaction = self._interaction_store.focus_camera_on(module_id)
                    self.interaction_snapshot_changed.emit(interaction)
                    self._refresh_navigation_hud()
                    return
            if visual_id.startswith("spatial:project:"):
                project_id = visual_id[len("spatial:project:") :]
                if project_id in self._project_nodes_by_id:
                    self.select_project_identity(project_id, focus=False)
                    interaction = self._interaction_store.focus_camera_on(project_id)
                    self.interaction_snapshot_changed.emit(interaction)
                    self._refresh_navigation_hud()
                    return

    def _rebuild_runtime_paths(self) -> None:
        channel_snapshot = self._runtime_spatial_channels.get(self._active_project_id)
        if channel_snapshot is not None and channel_snapshot.accepted:
            for path_id, item in tuple(self._runtime_path_items.items()):
                item.setParentItem(None)
                self.scene().removeItem(item)
                self._runtime_path_items.pop(path_id, None)
            self._rebuild_runtime_channel_layers(channel_snapshot)
            return
        self._clear_runtime_channel_layers()
        if self._runtime_spatial_channels_authoritative:
            for path_id, item in tuple(self._runtime_path_items.items()):
                item.setParentItem(None)
                self.scene().removeItem(item)
                self._runtime_path_items.pop(path_id, None)
            self._sync_runtime_animation_timer()
            return
        overlay = self._runtime_overlays.get(self._active_project_id)
        centers = self._projection_node_centers()
        available = set(centers)
        paths = [
            item
            for item in (
                overlay.paths
                if overlay is not None
                and self._semantic_display_policy().show_runtime_paths
                and self._same_space_mode_projection.show_runtime_paths
                else ()
            )
            if item.source_visual_entity_id in available
            and item.target_visual_entity_id in available
        ]
        state_priority = {
            SpatialRuntimeState.FAILED: 0,
            SpatialRuntimeState.INVALID: 1,
            SpatialRuntimeState.REFUSED: 2,
            SpatialRuntimeState.STALE: 3,
            SpatialRuntimeState.ACTIVE: 4,
            SpatialRuntimeState.PAUSED: 5,
            SpatialRuntimeState.WAITING_FOR_INPUT: 6,
            SpatialRuntimeState.WAITING: 7,
        }
        paths.sort(
            key=lambda item: (
                state_priority.get(item.state, 8),
                -int(item.source_sequence),
                item.path_id,
            )
        )
        incoming = {
            item.path_id: item
            for item in paths[: self._display_preferences.max_runtime_paths]
        }
        for path_id in tuple(self._runtime_path_items):
            if path_id not in incoming:
                item = self._runtime_path_items.pop(path_id)
                item.setParentItem(None)
                self.scene().removeItem(item)
        structural_content_item = self._structural_content_item(
            self._active_project_id
        )
        for path_id, projection in incoming.items():
            item = self._runtime_path_items.get(path_id)
            if item is None:
                item = _SpatialRuntimeLineItem(projection)
                self.scene().addItem(item)
                self._runtime_path_items[path_id] = item
            else:
                item.set_projection(projection)
            if item.parentItem() is not structural_content_item:
                item.setParentItem(structural_content_item)
        self._update_runtime_path_geometry()
        self._update_scene_diagnostic_path_geometry()
        self._apply_failure_path_styles()
        active_ids = [
            path_id
            for path_id, item in sorted(self._runtime_path_items.items())
            if item.projection.state is SpatialRuntimeState.ACTIVE
        ]
        animated = set(
            active_ids[: self._display_preferences.max_animated_runtime_paths]
        )
        for path_id, item in self._runtime_path_items.items():
            item.set_motion_enabled(
                not self._display_preferences.reduced_motion and path_id in animated
            )
        self._sync_runtime_animation_timer()

    def _clear_runtime_channel_layers(self) -> None:
        for mapping in (self._runtime_topology_channel_items, self._runtime_trace_event_items):
            for item in tuple(mapping.values()):
                item.setParentItem(None)
                self.scene().removeItem(item)
            mapping.clear()
        self._trace_cursor_item.set_snapshot(None)

    def _rebuild_runtime_channel_layers(
        self, snapshot: RuntimeSpatialChannelsSnapshot
    ) -> None:
        show_layers = bool(
            self._semantic_display_policy().show_runtime_paths
            and self._same_space_mode_projection.show_runtime_paths
            and self._unified_semantic_band in {
                UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
                UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
            }
        )
        centers = self._projection_node_centers()
        available = set(centers)
        topology_rows = tuple(
            item for item in snapshot.topology_channels
            if item.source_visual_entity_id in available
            and item.target_visual_entity_id in available
        ) if show_layers else ()
        trace_rows = tuple(
            item for item in snapshot.trace_events
            if item.source_visual_entity_id in available
            and item.target_visual_entity_id in available
        ) if show_layers else ()
        topology_rows = topology_rows[: self._display_preferences.max_runtime_paths]
        trace_budget = max(0, self._display_preferences.max_runtime_paths - len(topology_rows))
        trace_rows = trace_rows[-trace_budget:] if trace_budget else ()

        incoming_topology = {item.channel_id: item for item in topology_rows}
        for channel_id in tuple(self._runtime_topology_channel_items):
            if channel_id not in incoming_topology:
                item = self._runtime_topology_channel_items.pop(channel_id)
                item.setParentItem(None)
                self.scene().removeItem(item)
        highlighted_channels = set(snapshot.cursor.highlighted_topology_channel_ids)
        structural_content_item = self._structural_content_item(
            self._active_project_id
        )
        for channel_id, projection in incoming_topology.items():
            item = self._runtime_topology_channel_items.get(channel_id)
            if item is None:
                item = _SpatialTopologyChannelLineItem(projection)
                self.scene().addItem(item)
                self._runtime_topology_channel_items[channel_id] = item
            else:
                item.set_projection(projection)
            if item.parentItem() is not structural_content_item:
                item.setParentItem(structural_content_item)
            item.set_cursor_highlighted(channel_id in highlighted_channels)

        incoming_trace = {item.trace_event_id: item for item in trace_rows}
        for trace_id in tuple(self._runtime_trace_event_items):
            if trace_id not in incoming_trace:
                item = self._runtime_trace_event_items.pop(trace_id)
                item.setParentItem(None)
                self.scene().removeItem(item)
        selected_sequence = snapshot.cursor.selected_sequence
        animated_ids: list[str] = []
        for trace_id, projection in incoming_trace.items():
            item = self._runtime_trace_event_items.get(trace_id)
            if item is None:
                item = _SpatialTraceEventLineItem(projection)
                self.scene().addItem(item)
                self._runtime_trace_event_items[trace_id] = item
            else:
                item.set_projection(projection)
            if item.parentItem() is not structural_content_item:
                item.setParentItem(structural_content_item)
            item.set_cursor_selected(projection.sequence == selected_sequence)
            if projection.state is SpatialRuntimeState.ACTIVE:
                animated_ids.append(trace_id)
        animated = set(
            animated_ids[-self._display_preferences.max_animated_runtime_paths:]
        )
        for trace_id, item in self._runtime_trace_event_items.items():
            item.set_motion_enabled(
                not self._display_preferences.reduced_motion and trace_id in animated
            )
        self._update_runtime_channel_geometry()
        self._trace_cursor_item.set_snapshot(snapshot if show_layers else None)
        if self._trace_cursor_item.parentItem() is not structural_content_item:
            self._trace_cursor_item.setParentItem(structural_content_item)
        if self._trace_cursor_item.isVisible():
            project_item = self._items.get(self._active_project_id)
            anchor = (
                project_item.sceneBoundingRect().bottomLeft()
                if project_item is not None else QPointF(0.0, 0.0)
            )
            if structural_content_item is not None:
                anchor = structural_content_item.mapFromScene(anchor)
            self._trace_cursor_item.setPos(anchor.x() + 30.0, anchor.y() - 90.0)
        self._sync_runtime_animation_timer()

    def _update_runtime_channel_geometry(self) -> None:
        centers = self._projection_node_centers()
        for item in self._runtime_topology_channel_items.values():
            source = centers.get(item.projection.source_visual_entity_id)
            target = centers.get(item.projection.target_visual_entity_id)
            if source is not None and target is not None:
                parent_item = item.parentItem()
                if parent_item is not None:
                    source = parent_item.mapFromScene(source)
                    target = parent_item.mapFromScene(target)
                item.setLine(source.x(), source.y(), target.x(), target.y())
        for item in self._runtime_trace_event_items.values():
            source = centers.get(item.projection.source_visual_entity_id)
            target = centers.get(item.projection.target_visual_entity_id)
            if source is not None and target is not None:
                parent_item = item.parentItem()
                if parent_item is not None:
                    source = parent_item.mapFromScene(source)
                    target = parent_item.mapFromScene(target)
                item.setLine(source.x(), source.y(), target.x(), target.y())
        self._update_scene_diagnostic_path_geometry()

    def _update_runtime_path_geometry(self) -> None:
        if self._runtime_topology_channel_items or self._runtime_trace_event_items:
            self._update_runtime_channel_geometry()
            return
        centers = self._projection_node_centers()
        for item in self._runtime_path_items.values():
            source = centers.get(item.projection.source_visual_entity_id)
            target = centers.get(item.projection.target_visual_entity_id)
            if source is not None and target is not None:
                parent_item = item.parentItem()
                if parent_item is not None:
                    source = parent_item.mapFromScene(source)
                    target = parent_item.mapFromScene(target)
                item.setLine(source.x(), source.y(), target.x(), target.y())
        self._update_scene_diagnostic_path_geometry()

    def _apply_failure_path_styles(self) -> None:
        blocked = {
            item.path_id: item.reason
            for item in (
                self._failure_drilldown.blocked_paths
                if (
                    self._failure_drilldown is not None
                    and self._same_space_mode_projection.show_failure_diagnostics
                )
                else ()
            )
        }
        for path_id, item in self._runtime_path_items.items():
            item.set_blocked_by_failure(path_id in blocked, blocked.get(path_id, ""))

    def _sync_fact_motion_contexts(self) -> None:
        """Admit motion only for the single selected presentation context.

        Runtime facts remain visible on every item; displacement/particles are
        bounded to the focused project and a small priority-ordered module set.
        """

        interaction = self._interaction_store.snapshot()
        active_project = str(self._active_project_id or "")
        selected_identity = str(interaction.selected_identity or "")
        focused_identity = str(interaction.camera_focus_target or "")
        project_motion_id = active_project or (
            selected_identity if selected_identity in self._items else focused_identity
        )
        for project_id, item in self._items.items():
            item.set_fact_motion_context(
                reduced_motion=self._display_preferences.reduced_motion,
                selected_run_visible=bool(
                    item.runtime_entity is not None and project_id == project_motion_id
                ),
            )

        priority = {
            FactDrivenMotionKind.FAULT_ORIGIN_PULSE: 0,
            FactDrivenMotionKind.COMPLETION_PULSE: 1,
            FactDrivenMotionKind.ACTIVE_FLOW: 2,
            FactDrivenMotionKind.NONE: 9,
        }
        candidates = [
            (
                0 if module_id in {selected_identity, focused_identity} else 1,
                priority.get(item._fact_motion.kind, 9),
                module_id,
            )
            for module_id, item in self._module_items.items()
            if item.runtime_entity is not None
            and item._fact_motion.kind is not FactDrivenMotionKind.NONE
        ]
        candidates.sort()
        admitted = {
            module_id
            for _, _, module_id in candidates[
                : self._display_preferences.max_animated_runtime_paths
            ]
        }
        for module_id, item in self._module_items.items():
            item.set_fact_motion_context(
                reduced_motion=self._display_preferences.reduced_motion,
                selected_run_visible=module_id in admitted,
            )
        state_tokens = tuple(
            dict.fromkeys(
                [
                    item.runtime_entity.visual_state.value
                    for item in (*self._items.values(), *self._module_items.values())
                    if item.runtime_entity is not None
                ]
            )
        )
        base_description = self.accessibleDescription().split("；运行视觉：", 1)[0]
        state_text = "、".join(state_tokens) if state_tokens else "无"
        motion_text = "减少动态" if self._display_preferences.reduced_motion else "事实驱动"
        self.setAccessibleDescription(
            f"{base_description}；运行视觉：{state_text}；动效：{motion_text}。"
        )

    def _sync_runtime_animation_timer(self) -> None:
        self._sync_fact_motion_contexts()
        should_run = (
            self.isVisible()
            and not self._display_preferences.reduced_motion
            and (
                any(item.animated for item in self._runtime_path_items.values())
                or any(item.animated for item in self._runtime_trace_event_items.values())
                or any(item.fact_motion_active for item in self._items.values())
                or any(item.fact_motion_active for item in self._module_items.values())
            )
        )
        if should_run:
            if not self._runtime_animation_timer.isActive():
                self._runtime_animation_timer.start()
        else:
            self._runtime_animation_timer.stop()

    def _advance_runtime_paths(self) -> None:
        if not self.isVisible() or self._display_preferences.reduced_motion:
            self._runtime_animation_timer.stop()
            return
        active = False
        for item in self._runtime_path_items.values():
            if item.animated:
                item.advance_signal()
                active = True
        for item in self._runtime_trace_event_items.values():
            if item.animated:
                item.advance_signal()
                active = True
        for item in self._items.values():
            if item.advance_fact_motion():
                active = True
        for item in self._module_items.values():
            if item.advance_fact_motion():
                active = True
        if not active:
            self._runtime_animation_timer.stop()

    def _select_module(self, module_id: str) -> None:
        self._set_presentation_module_owner(module_id)
        interaction = self._interaction_store.select(module_id)
        self._rebuild_modules(sync_visual=False)
        self._sync_item_visual_state()
        self.module_selected.emit(module_id)
        self.interaction_snapshot_changed.emit(interaction)
        self._refresh_navigation_hud()

    def _hover_module(self, module_id: str) -> None:
        interaction = self._interaction_store.hover(module_id)
        self.interaction_snapshot_changed.emit(interaction)

    def selected_project_id(self) -> str:
        selected = self._interaction_store.snapshot().selected_identity
        if selected in self._project_nodes_by_id:
            return selected
        return self._active_project_id

    def selected_module_id(self) -> str:
        selected = self._interaction_store.snapshot().selected_identity
        return selected if selected in self._module_nodes_by_id else ""

    def select_module_identity(self, module_id: str, *, focus: bool = False) -> bool:
        target = str(module_id or "")
        if target not in self._module_nodes_by_id:
            return False
        self._select_module(target)
        return self.focus_selected_module() if focus else True

    def select_project_identity(self, project_id: str, *, focus: bool = False) -> bool:
        target = str(project_id or "")
        if target not in self._project_nodes_by_id:
            return False
        interaction = self._interaction_store.select(target)
        self._refresh_project_materialization()
        self._sync_item_visual_state()
        self.project_selected.emit(target)
        self.interaction_snapshot_changed.emit(interaction)
        self._refresh_navigation_hud()
        return self.focus_selected_project() if focus else True

    def activate_selected_module(self) -> bool:
        module_id = self.selected_module_id()
        if not module_id:
            return False
        return self.advance_module_semantic_layer(module_id)

    def can_enter_l4(self, module_id: str) -> bool:
        target = str(module_id or "")
        projection = self._l4_projections_by_module_id.get(target)
        return bool(
            target in self._module_nodes_by_id
            and self._l4_projection_is_admissible(projection)
        )

    def advance_module_semantic_layer(self, module_id: str) -> bool:
        """Advance one formal module inside the same Unified Scene.

        Module activation is a semantic-camera action, not an editor navigation
        request.  L2 activation focuses the module into L3; L3 activation admits
        the existing scene-native L4 projection when the saved association exists.
        The exact GraphCanvas remains available only through the explicit editor
        affordance and never masquerades as L4.
        """

        target = str(module_id or "")
        if target not in self._module_nodes_by_id:
            return False
        if self.selected_module_id() != target:
            self._select_module(target)
        if self._unified_semantic_band in {
            UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW,
            UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY,
            UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
        }:
            return self.focus_selected_module()
        if self._unified_semantic_band is UnifiedSemanticZoomBand.L4_NODE_DEBUG:
            return True
        if not self.can_enter_l4(target):
            return False
        node = self._module_nodes_by_id.get(target)
        if node is None:
            return False
        projection = self._l4_projections_by_module_id.get(target)
        l4_scene_rect = self._l4_scene_rect(target, projection)
        item = self._module_items.get(target)
        center = (
            l4_scene_rect.center()
            if not l4_scene_rect.isNull()
            else item.sceneBoundingRect().center()
            if item is not None
            else self._module_scene_rect_from_projection(node).center()
        )
        interaction = self._interaction_store.focus_camera_on(target)
        self.interaction_snapshot_changed.emit(interaction)
        snapshot = self._viewport_store.update(
            center_x=center.x(),
            center_y=center.y(),
            zoom=max(1.82, self.viewport_snapshot.zoom),
        )
        self._apply_viewport_snapshot(snapshot)
        self._rebuild_modules(sync_visual=False)
        self._sync_item_visual_state()
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("enter-l4-node-layer")
        return self._unified_semantic_band is UnifiedSemanticZoomBand.L4_NODE_DEBUG

    def focus_selected_module(self) -> bool:
        module_id = self.selected_module_id()
        node = self._module_nodes_by_id.get(module_id)
        if node is None:
            return False
        interaction = self._interaction_store.focus_camera_on(module_id)
        self.interaction_snapshot_changed.emit(interaction)
        item = self._module_items.get(module_id)
        center = (
            item.sceneBoundingRect().center()
            if item is not None
            else self._module_scene_rect_from_projection(node).center()
        )
        snapshot = self._viewport_store.update(
            center_x=center.x(),
            center_y=center.y(),
            zoom=max(1.32, self.viewport_snapshot.zoom),
        )
        self._apply_viewport_snapshot(snapshot)
        self._rebuild_modules(sync_visual=False)
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("focus-module")
        return True

    def reset_project_view(self) -> None:
        if self._module_nodes_by_id:
            rects = tuple(
                self._module_scene_rect_from_projection(node)
                for node in self._module_nodes_by_id.values()
            )
            valid_rects = tuple(rect for rect in rects if rect.isValid())
            if valid_rects:
                left = min(rect.left() for rect in valid_rects)
                top = min(rect.top() for rect in valid_rects)
                right = max(rect.right() for rect in valid_rects)
                bottom = max(rect.bottom() for rect in valid_rects)
                center = QRectF(left, top, right - left, bottom - top).center()
            else:
                center = self._project_origin(self._active_project_id)
        else:
            center = self._project_origin(self._active_project_id)
        snapshot = self._viewport_store.update(
            center_x=center.x(), center_y=center.y(), zoom=0.68
        )
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("project-overview")

    def capture_portal_scene_context(self):
        """Capture the exact spatial camera/focus/selection before opening Portal."""

        return self.viewport_snapshot, self.interaction_snapshot

    def restore_portal_scene_context(
        self,
        viewport: SpatialViewportSnapshot,
        interaction: SpatialInteractionSnapshot,
    ) -> None:
        """Restore spatial context without touching route or Blueprint editor state."""

        if not isinstance(viewport, SpatialViewportSnapshot):
            raise TypeError("viewport must be SpatialViewportSnapshot")
        if not isinstance(interaction, SpatialInteractionSnapshot):
            raise TypeError("interaction must be SpatialInteractionSnapshot")
        restored_viewport = self._viewport_store.update(
            center_x=viewport.center_x,
            center_y=viewport.center_y,
            zoom=viewport.zoom,
        )
        restored_interaction = self._interaction_store.update(
            selected_identity=interaction.selected_identity,
            hover_identity=interaction.hover_identity,
            camera_focus_target=interaction.camera_focus_target,
        )
        self._apply_viewport_snapshot(restored_viewport)
        self._rebuild_modules(sync_visual=False)
        self._sync_item_visual_state()
        self.viewport_snapshot_changed.emit(restored_viewport)
        self.interaction_snapshot_changed.emit(restored_interaction)
        self._refresh_navigation_hud()

    @property
    def portal_anchor_module_id(self) -> str:
        return str(self._portal_anchor_module_id or "")

    def set_portal_anchor(self, module_id: str, *, focus: bool = True) -> bool:
        target = str(module_id or "")
        translated = self._translated_internal_projection()
        valid_ids = {
            node.source_view.identity.module_id
            for node in (translated.modules if translated is not None else ())
        }
        if target and target not in valid_ids:
            # Fail closed and discard any previous anchor.  A failed Portal open
            # must not leave Canvas and overlay identities disagreeing.
            self._portal_anchor_module_id = ""
            self._schedule_spatial_materialization_refresh()
            return False
        self._portal_anchor_module_id = target
        if target:
            if focus:
                interaction = self._interaction_store.focus_camera_on(target)
                self.interaction_snapshot_changed.emit(interaction)
            self._rebuild_modules(sync_visual=False)
            self._sync_item_visual_state()
        return True

    def clear_portal_anchor(self) -> None:
        self._portal_anchor_module_id = ""
        self._schedule_spatial_materialization_refresh()

    def portal_anchor_scene_rect(self) -> QRectF:
        target = str(self._portal_anchor_module_id or "")
        if not target:
            return QRectF()
        translated = self._translated_internal_projection()
        node = next(
            (
                candidate
                for candidate in (translated.modules if translated is not None else ())
                if candidate.source_view.identity.module_id == target
            ),
            None,
        )
        if node is None:
            # Never degrade a missing module anchor to the whole project cell.
            # Portal geometry is identity-bound and must fail closed.
            return QRectF()
        item = self._module_items.get(target)
        if item is not None:
            return item.sceneBoundingRect()
        return self._module_scene_rect_from_projection(node)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        # Presentation ownership follows the user's camera lens, not only the
        # viewport centre and never the formal navigation route.
        self._presentation_probe_scene_pos = self.mapToScene(
            event.position().toPoint()
        )
        super().wheelEvent(event)

    def _lock_presentation_owner_at_view_position(self, position) -> bool:
        item = self.itemAt(position)
        while item is not None:
            if isinstance(item, _SpatialModuleItem):
                project_id = str(self._module_owner_by_id.get(item.module_id, "") or "")
                return self._lock_presentation_focus(
                    project_id=project_id,
                    module_id=item.module_id,
                    acquisition_source=PresentationFocusAcquisitionSource.POINTER,
                )
            if isinstance(item, _SpatialProjectItem):
                return self._lock_presentation_focus(
                    project_id=item.project_id,
                    acquisition_source=PresentationFocusAcquisitionSource.POINTER,
                )
            item = item.parentItem()
        return False

    def _sync_item_visual_state(self) -> None:
        # ProjectSemanticCanvas.__init__ invokes this virtual method before the
        # Unified-specific QObject graph is fully initialized.
        if not hasattr(self, "_module_items"):
            ProjectSemanticCanvas._sync_item_visual_state(self)
            return
        self._resolve_presentation_owner_for_view()
        self._update_unified_semantic_band()
        # L1 hides but retains the project owner.  After an adjacent L1 -> L2
        # transition, resolve the newly visible lens module in the same refresh so
        # the next real camera revision can enter L3.  The semantic revision gate
        # still forbids this refresh from consuming a second band transition.
        if self._unified_semantic_band in {
            UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
            UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
            UnifiedSemanticZoomBand.L4_NODE_DEBUG,
        }:
            before_module_owner = self._presentation_module_id
            self._resolve_presentation_owner_for_view()
            if self._presentation_module_id != before_module_owner:
                self._update_unified_semantic_band()
        interaction = self._interaction_store.snapshot()
        selected = interaction.selected_identity
        world_band = self._viewport_store.snapshot().semantic_band
        self._module_band = project_internal_zoom_band(
            self.viewport_snapshot.zoom,
            self._module_band,
        )
        deep_band = self._unified_semantic_band in {
            UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
            UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
            UnifiedSemanticZoomBand.L4_NODE_DEBUG,
        }
        for project_id, item in self._items.items():
            item.set_unified_semantic_band(self._unified_semantic_band)
            item.set_semantic_band(world_band)
            project_selected = (
                project_id == selected or project_id == self._active_project_id
            )
            item.set_visual_selection(
                project_selected,
                bool(deep_band and self._active_project_id and project_id != self._active_project_id),
            )
        module_target = self._presentation_module_target()
        show_module_bodies = self._unified_semantic_band in {
            UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY,
            UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS,
            UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
            UnifiedSemanticZoomBand.L4_NODE_DEBUG,
        }
        for module_id, item in self._module_items.items():
            # L1 keeps the same module item, parent and formal position while the
            # semantic policy reduces its paint and removes interaction authority.
            item.setVisible(show_module_bodies)
            item.set_unified_semantic_band(self._unified_semantic_band)
            item.set_semantic_band(self._module_band)
            dimmed = bool(
                module_target
                and module_id != module_target
                and self._unified_semantic_band
                in {
                    UnifiedSemanticZoomBand.L3_MODULE_FOCUS,
                    UnifiedSemanticZoomBand.L4_NODE_DEBUG,
                }
            )
            item.set_visual_selection(module_id == selected, dimmed)
        for item in self._module_aggregate_items.values():
            item.setVisible(show_module_bodies)
        self._sync_module_cluster_hulls()
        self._sync_module_local_ecology_items()
        self._sync_l4_projection_items()
        self._sync_live_orchestrator_and_task_flow()
        self._sync_relation_visual_state()
        self._sync_semantic_object_admissions()
        self._update_semantic_context_indicator()

    def _update_semantic_context_indicator(self) -> None:
        if getattr(self, "_unified_projection_commit_in_progress", False):
            return
        if not hasattr(self, "_navigation_hud"):
            return
        self._assert_unified_projection_state_consistent()
        state = self._navigation_state
        route_level = (
            state.current_level
            if state is not None
            else (
                NavigationLevel.MODULE_SPACE
                if self._active_project_id
                else NavigationLevel.PROJECT_SPACE
            )
        )
        navigation_revision = state.revision if state is not None else 0
        context = build_unified_semantic_context_snapshot(
            band=self._unified_semantic_band,
            route_level=route_level,
            zoom=self.viewport_snapshot.zoom,
            interaction=self._interaction_store.snapshot(),
            navigation_revision=navigation_revision,
            viewport_revision=self.viewport_snapshot.viewport_revision,
        )
        if context != self._semantic_context_snapshot:
            self._semantic_context_snapshot = context
            self.semantic_context_changed.emit(context)
        route_labels = {
            NavigationLevel.PROJECT_SPACE: "项目空间",
            NavigationLevel.MODULE_SPACE: "模块空间",
            NavigationLevel.MODULE_DETAIL: "模块详情",
            NavigationLevel.EDITOR_PORTAL: "编辑器 Portal",
            NavigationLevel.EXISTING_EDITOR: "现有编辑器",
        }
        band_labels = {
            UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW: "L0 世界总览",
            UnifiedSemanticZoomBand.L1_PROJECT_SUMMARY: "L1 项目摘要",
            UnifiedSemanticZoomBand.L2_PROJECT_INTERNALS: "L2 项目内部",
            UnifiedSemanticZoomBand.L3_MODULE_FOCUS: "L3 模块聚焦",
            UnifiedSemanticZoomBand.L4_NODE_DEBUG: "L4 节点调试",
        }
        self._navigation_hud.set_context_indicator(
            route_label=route_labels.get(route_level, route_level.value),
            view_label=band_labels[self._unified_semantic_band],
            mismatch=context.context_mismatch,
        )

    def _refresh_navigation_hud(self) -> None:
        if getattr(self, "_unified_projection_commit_in_progress", False):
            return
        self._assert_unified_projection_state_consistent()
        projection = getattr(self, "_unified_projection", None)
        if projection is None:
            ProjectSemanticCanvas._refresh_navigation_hud(self)
            self._update_semantic_context_indicator()
            return
        failed_ids: list[str] = []
        runtime_revision = 0
        for overlay in self._runtime_overlays.values():
            runtime_revision = max(
                runtime_revision,
                int(overlay.view_revision),
                int(overlay.trace_revision),
                int(overlay.topology_revision),
            )
            entity = overlay.project_entity
            if entity is not None and entity.state is SpatialRuntimeState.FAILED:
                failed_ids.append(entity.visual_entity_id)
        if self._failure_drilldown is not None and self._failure_drilldown.accepted:
            failed_ids.append(self._failure_drilldown.selected_visual_entity_id)

        world = projection.world
        if self._transient_project_positions:
            world = replace(
                world,
                projects=tuple(
                    replace(
                        node,
                        anchor_x=self._transient_project_positions.get(
                            node.identity.project_id,
                            (node.anchor_x, node.anchor_y),
                        )[0],
                        anchor_y=self._transient_project_positions.get(
                            node.identity.project_id,
                            (node.anchor_x, node.anchor_y),
                        )[1],
                    )
                    for node in world.projects
                ),
            )
        display_internal = self._display_internal_projection()
        minimap_projection = unified_hierarchical_scene_with_presentation_owner(
            projection,
            world=world,
            active_project_id=self._active_project_id,
            active_project=display_internal,
        )
        minimap = build_unified_minimap_snapshot(
            minimap_projection,
            band=self._unified_semantic_band,
            viewport_rect=self._viewport_scene_rect(),
            interaction=self._interaction_store.snapshot(),
            failed_visual_entity_ids=failed_ids,
            viewport_revision=self.viewport_snapshot.viewport_revision,
            runtime_revision=runtime_revision,
        )
        self._navigation_hud.set_minimap_snapshot(minimap)
        self._navigation_hud.set_history_snapshot(self._viewport_history.snapshot())
        self._update_semantic_context_indicator()

    def _commit_viewport_history(self, reason: str) -> None:
        if getattr(self, "_unified_projection", None) is None:
            return
        viewport = self.viewport_snapshot
        band = self._unified_semantic_band.value
        if reason == "zoom" and not zoom_history_checkpoint_is_meaningful(
            self._viewport_history.snapshot(),
            surface=SpatialViewportSurface.PROJECT_WORLD,
            scope_id="unified-scene",
            zoom=viewport.zoom,
            semantic_band=band,
        ):
            self._refresh_navigation_hud()
            return
        interaction = self._interaction_store.snapshot()
        self._viewport_history.record(
            surface=SpatialViewportSurface.PROJECT_WORLD,
            scope_id="unified-scene",
            center_x=viewport.center_x,
            center_y=viewport.center_y,
            zoom=viewport.zoom,
            semantic_band=band,
            observed_identity=(
                interaction.camera_focus_target or interaction.selected_identity
            ),
            reason=reason,
            source_viewport_revision=viewport.viewport_revision,
        )
        self._refresh_navigation_hud()

    def _restore_history_entry(self, entry) -> bool:
        if (
            entry is None
            or entry.surface is not SpatialViewportSurface.PROJECT_WORLD
            or entry.scope_id != "unified-scene"
        ):
            return False
        snapshot = self._viewport_store.update(
            center_x=entry.center_x,
            center_y=entry.center_y,
            zoom=entry.zoom,
        )
        self._apply_viewport_snapshot(snapshot)
        self.viewport_snapshot_changed.emit(snapshot)
        self._refresh_navigation_hud()
        return True

    def reset_world_view(self) -> None:
        rect = _qrect_from_projection(self._content_scene_rect())
        center = rect.center() if rect.isValid() else QPointF(0.0, 0.0)
        snapshot = self._viewport_store.update(
            center_x=center.x(), center_y=center.y(), zoom=0.42
        )
        self._apply_viewport_snapshot(snapshot)
        self._refresh_spatial_materialization()
        self.viewport_snapshot_changed.emit(snapshot)
        self._commit_viewport_history("world-overview")

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._presentation_probe_scene_pos = self.mapToScene(
            event.position().toPoint()
        )
        # Explicit manual-pan gestures must win before readonly runtime fact selection
        # or module interaction.  The base implementation owns the one pan engine.
        if _spatial_pan_gesture_allowed(
            self,
            event,
            self.input_profile,
            space_pressed=self._space_pressed,
        ):
            super().mousePressEvent(event)
            return

        if event.button() == Qt.LeftButton and self._runtime_paths_visible():
            item = self.itemAt(event.position().toPoint())
            if isinstance(item, _SpatialDiagnosticPathLineItem):
                self.runtime_fact_selected.emit("diagnostic_path", item.projection.path_id)
                event.accept()
                return
            if isinstance(item, _SpatialTraceEventLineItem):
                self.runtime_fact_selected.emit("trace_event", item.projection.trace_event_id)
                event.accept()
                return
            if isinstance(item, _SpatialTopologyChannelLineItem):
                self.runtime_fact_selected.emit("topology_channel", item.projection.channel_id)
                event.accept()
                return
            if isinstance(item, _SpatialRuntimeLineItem):
                self.runtime_fact_selected.emit("path", item.projection.path_id)
                event.accept()
                return
            if isinstance(item, _SpatialModuleItem) and item.runtime_entity is not None:
                self.runtime_fact_selected.emit(
                    "entity", item.runtime_entity.visual_entity_id
                )
                event.accept()
                return
        if event.button() == Qt.LeftButton:
            self._lock_presentation_owner_at_view_position(
                event.position().toPoint()
            )
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        try:
            super().mouseReleaseEvent(event)
        finally:
            if self._presentation_focus_state.interaction_locked:
                self._unlock_presentation_focus()
                self._resolve_presentation_owner_for_view()
                self._update_unified_semantic_band()
                self._refresh_navigation_hud()

    def _cycle_module_selection(self, direction: int) -> bool:
        ordered = [
            node.source_view.identity.module_id
            for node in sorted(
                self._module_nodes_by_id.values(),
                key=lambda node: (node.stable_order, node.source_view.identity.module_id),
            )
        ]
        if not ordered:
            return False
        current = self.selected_module_id()
        try:
            index = ordered.index(current)
        except ValueError:
            index = -1 if direction > 0 else 0
        target = ordered[(index + direction) % len(ordered)]
        self._select_module(target)
        item = self._module_items.get(target)
        if item is not None:
            item.setFocus(Qt.TabFocusReason)
        return True

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self._active_project_id:
            if event.key() in {Qt.Key_Right, Qt.Key_Down, Qt.Key_Tab}:
                if self._cycle_module_selection(1):
                    event.accept()
                    return
            if event.key() in {Qt.Key_Left, Qt.Key_Up, Qt.Key_Backtab}:
                if self._cycle_module_selection(-1):
                    event.accept()
                    return
            if event.key() in {Qt.Key_Return, Qt.Key_Enter}:
                if self.activate_selected_module():
                    event.accept()
                    return
            if event.key() == Qt.Key_F and self.focus_selected_module():
                event.accept()
                return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_runtime_animation_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._runtime_animation_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._runtime_animation_timer.stop()
        super().closeEvent(event)


__all__ = [
    "PROJECT_SEMANTIC_CANVAS_CONTRACT",
    "PROJECT_INTERNAL_SEMANTIC_CANVAS_CONTRACT",
    "ProjectSemanticCanvas",
    "ProjectInternalSemanticCanvas",
    "UNIFIED_HIERARCHICAL_SCENE_CANVAS_CONTRACT",
    "UnifiedHierarchicalSceneCanvas",
]
