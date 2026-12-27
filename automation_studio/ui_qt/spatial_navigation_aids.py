from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from math import isclose
from typing import Iterable

from .project_spatial_scene import (
    ProjectInternalSceneProjection,
    SpatialInteractionSnapshot,
    SpatialInternalViewportSnapshot,
    SpatialSceneProjection,
    SpatialViewportSnapshot,
    UnifiedHierarchicalSceneProjection,
    UnifiedSemanticZoomBand,
)

SPATIAL_NAVIGATION_AIDS_SCHEMA = "spatial_navigation_aids_v0_1"
SPATIAL_NAVIGATION_AIDS_CONTRACT = (
    "readonly_minimap_bounded_camera_history_without_second_navigation_fact_v0_1"
)
DEFAULT_VIEWPORT_HISTORY_CAPACITY = 32
DEFAULT_ZOOM_HISTORY_RATIO_THRESHOLD = 1.35
DEFAULT_SPATIAL_CANVAS_MIN_HALF_EXTENT = 6000.0
DEFAULT_SPATIAL_CANVAS_MARGIN_MULTIPLIER = 2.0
DEFAULT_SPATIAL_ITEM_MAX_SCREEN_SCALE = 1.35


class SpatialViewportSurface(str, Enum):
    PROJECT_WORLD = "PROJECT_WORLD"
    PROJECT_INTERNAL = "PROJECT_INTERNAL"


@dataclass(frozen=True, slots=True)
class SpatialRectProjection:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height




def _union_rects(left: SpatialRectProjection, right: SpatialRectProjection) -> SpatialRectProjection:
    x = min(left.x, right.x)
    y = min(left.y, right.y)
    r = max(left.right, right.right)
    b = max(left.bottom, right.bottom)
    return SpatialRectProjection(x, y, max(1.0, r - x), max(1.0, b - y))


def expanded_spatial_scene_rect(
    *,
    content_rect: SpatialRectProjection,
    center_x: float,
    center_y: float,
    viewport_width_px: float,
    viewport_height_px: float,
    zoom: float,
    existing_rect: SpatialRectProjection | None = None,
    min_half_extent: float = DEFAULT_SPATIAL_CANVAS_MIN_HALF_EXTENT,
    margin_multiplier: float = DEFAULT_SPATIAL_CANVAS_MARGIN_MULTIPLIER,
) -> SpatialRectProjection:
    """Return a retained, expandable scene rect so panning works even when content fits.

    The result is editing/view state only. It is deliberately independent of RuntimePlan,
    navigation routes and execution ordering. Existing extents are retained so the canvas
    expands as the camera travels instead of snapping back around the item bounds.
    """

    safe_zoom = max(0.05, float(zoom))
    visible_width = max(1.0, float(viewport_width_px)) / safe_zoom
    visible_height = max(1.0, float(viewport_height_px)) / safe_zoom
    half_width = max(float(min_half_extent), visible_width * float(margin_multiplier))
    half_height = max(float(min_half_extent), visible_height * float(margin_multiplier))
    camera_rect = SpatialRectProjection(
        float(center_x) - half_width,
        float(center_y) - half_height,
        half_width * 2.0,
        half_height * 2.0,
    )
    padded_content = SpatialRectProjection(
        content_rect.x - 800.0,
        content_rect.y - 800.0,
        max(1.0, content_rect.width + 1600.0),
        max(1.0, content_rect.height + 1600.0),
    )
    result = _union_rects(camera_rect, padded_content)
    if existing_rect is not None:
        result = _union_rects(result, existing_rect)
    return result


def bounded_item_visual_scale(
    level_of_detail: float,
    *,
    max_screen_scale: float = DEFAULT_SPATIAL_ITEM_MAX_SCREEN_SCALE,
) -> float:
    """Local paint scale that caps card/text growth while preserving semantic zoom."""

    lod = max(0.01, float(level_of_detail))
    cap = max(0.1, float(max_screen_scale))
    return 1.0 if lod <= cap else cap / lod


def zoom_history_checkpoint_is_meaningful(
    history: SpatialViewportHistorySnapshot,
    *,
    surface: SpatialViewportSurface,
    scope_id: str,
    zoom: float,
    semantic_band: str,
    ratio_threshold: float = DEFAULT_ZOOM_HISTORY_RATIO_THRESHOLD,
) -> bool:
    """Keep viewport history at observation-level granularity, not wheel-event granularity."""

    current = history.current
    if current is None or current.surface is not surface or current.scope_id != str(scope_id):
        return True
    if current.semantic_band != str(semantic_band):
        return True
    current_zoom = max(0.01, float(current.zoom))
    next_zoom = max(0.01, float(zoom))
    ratio = max(current_zoom / next_zoom, next_zoom / current_zoom)
    return ratio >= max(1.01, float(ratio_threshold))


@dataclass(frozen=True, slots=True)
class SpatialMinimapNodeProjection:
    visual_entity_id: str
    identity: str
    rect: SpatialRectProjection
    selected: bool = False
    focused: bool = False
    failed: bool = False


@dataclass(frozen=True, slots=True)
class SpatialMinimapSnapshot:
    schema: str
    contract: str
    surface: SpatialViewportSurface
    scope_id: str
    scene_rect: SpatialRectProjection
    viewport_rect: SpatialRectProjection
    nodes: tuple[SpatialMinimapNodeProjection, ...]
    source_layout_revision: int
    source_viewport_revision: int
    source_interaction_revision: int
    source_runtime_revision: int = 0


@dataclass(frozen=True, slots=True)
class SpatialViewportHistoryEntry:
    surface: SpatialViewportSurface
    scope_id: str
    center_x: float
    center_y: float
    zoom: float
    semantic_band: str
    observed_identity: str
    reason: str
    source_viewport_revision: int
    sequence: int


@dataclass(frozen=True, slots=True)
class SpatialViewportHistorySnapshot:
    schema: str
    contract: str
    entries: tuple[SpatialViewportHistoryEntry, ...]
    cursor: int
    revision: int

    @property
    def can_back(self) -> bool:
        return self.cursor > 0

    @property
    def can_forward(self) -> bool:
        return 0 <= self.cursor < len(self.entries) - 1

    @property
    def current(self) -> SpatialViewportHistoryEntry | None:
        if not self.entries or self.cursor < 0:
            return None
        return self.entries[self.cursor]


class SpatialViewportHistoryStore:
    """Bounded observation-camera history; it never owns a navigation route."""

    def __init__(self, *, capacity: int = DEFAULT_VIEWPORT_HISTORY_CAPACITY) -> None:
        if int(capacity) < 2:
            raise ValueError("viewport history capacity must be at least 2")
        self._capacity = int(capacity)
        self._entries: list[SpatialViewportHistoryEntry] = []
        self._cursor = -1
        self._revision = 0
        self._sequence = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    def snapshot(self) -> SpatialViewportHistorySnapshot:
        return SpatialViewportHistorySnapshot(
            schema=SPATIAL_NAVIGATION_AIDS_SCHEMA,
            contract=SPATIAL_NAVIGATION_AIDS_CONTRACT,
            entries=tuple(self._entries),
            cursor=self._cursor,
            revision=self._revision,
        )

    def clear(self) -> SpatialViewportHistorySnapshot:
        if self._entries or self._cursor != -1:
            self._entries.clear()
            self._cursor = -1
            self._revision += 1
        return self.snapshot()

    def record(
        self,
        *,
        surface: SpatialViewportSurface,
        scope_id: str,
        center_x: float,
        center_y: float,
        zoom: float,
        semantic_band: str,
        observed_identity: str = "",
        reason: str = "settled",
        source_viewport_revision: int = 0,
    ) -> SpatialViewportHistorySnapshot:
        if not str(scope_id or ""):
            raise ValueError("scope_id is required for viewport history")
        candidate = SpatialViewportHistoryEntry(
            surface=surface,
            scope_id=str(scope_id),
            center_x=float(center_x),
            center_y=float(center_y),
            zoom=float(zoom),
            semantic_band=str(semantic_band),
            observed_identity=str(observed_identity or ""),
            reason=str(reason or "settled"),
            source_viewport_revision=max(0, int(source_viewport_revision)),
            sequence=self._sequence + 1,
        )
        current = self.snapshot().current
        if current is not None and _same_observation(current, candidate):
            return self.snapshot()
        if self._cursor < len(self._entries) - 1:
            del self._entries[self._cursor + 1 :]
        self._sequence += 1
        candidate = replace(candidate, sequence=self._sequence)
        self._entries.append(candidate)
        if len(self._entries) > self._capacity:
            overflow = len(self._entries) - self._capacity
            del self._entries[:overflow]
        self._cursor = len(self._entries) - 1
        self._revision += 1
        return self.snapshot()

    def back(self) -> SpatialViewportHistoryEntry | None:
        if self._cursor <= 0:
            return None
        self._cursor -= 1
        self._revision += 1
        return self._entries[self._cursor]

    def forward(self) -> SpatialViewportHistoryEntry | None:
        if self._cursor < 0 or self._cursor >= len(self._entries) - 1:
            return None
        self._cursor += 1
        self._revision += 1
        return self._entries[self._cursor]


def _same_observation(
    left: SpatialViewportHistoryEntry,
    right: SpatialViewportHistoryEntry,
) -> bool:
    return (
        left.surface is right.surface
        and left.scope_id == right.scope_id
        and isclose(left.center_x, right.center_x, abs_tol=0.5)
        and isclose(left.center_y, right.center_y, abs_tol=0.5)
        and isclose(left.zoom, right.zoom, rel_tol=0.0, abs_tol=0.001)
        and left.semantic_band == right.semantic_band
        and left.observed_identity == right.observed_identity
    )


def viewport_history_record_from_snapshot(
    store: SpatialViewportHistoryStore,
    *,
    surface: SpatialViewportSurface,
    scope_id: str,
    viewport: SpatialViewportSnapshot | SpatialInternalViewportSnapshot,
    interaction: SpatialInteractionSnapshot,
    reason: str,
) -> SpatialViewportHistorySnapshot:
    band = getattr(viewport.semantic_band, "value", str(viewport.semantic_band))
    return store.record(
        surface=surface,
        scope_id=scope_id,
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


def _bounding_rect(rects: Iterable[SpatialRectProjection]) -> SpatialRectProjection:
    values = tuple(rects)
    if not values:
        return SpatialRectProjection(-100.0, -100.0, 200.0, 200.0)
    left = min(item.x for item in values)
    top = min(item.y for item in values)
    right = max(item.right for item in values)
    bottom = max(item.bottom for item in values)
    padding = 80.0
    return SpatialRectProjection(
        left - padding,
        top - padding,
        max(1.0, right - left + padding * 2.0),
        max(1.0, bottom - top + padding * 2.0),
    )


def build_project_minimap_snapshot(
    scene: SpatialSceneProjection,
    *,
    viewport_rect: SpatialRectProjection,
    interaction: SpatialInteractionSnapshot,
    failed_visual_entity_ids: Iterable[str] = (),
    viewport_revision: int = 0,
    runtime_revision: int = 0,
) -> SpatialMinimapSnapshot:
    failed = frozenset(str(item) for item in failed_visual_entity_ids)
    nodes = tuple(
        SpatialMinimapNodeProjection(
            visual_entity_id=node.visual_entity_id,
            identity=node.identity.project_id,
            rect=SpatialRectProjection(
                node.membrane_scene_x,
                node.membrane_scene_y,
                node.width,
                node.height,
            ),
            selected=node.identity.project_id == interaction.selected_identity,
            focused=node.identity.project_id == interaction.camera_focus_target,
            failed=node.visual_entity_id in failed,
        )
        for node in scene.projects
    )
    return SpatialMinimapSnapshot(
        schema=SPATIAL_NAVIGATION_AIDS_SCHEMA,
        contract=SPATIAL_NAVIGATION_AIDS_CONTRACT,
        surface=SpatialViewportSurface.PROJECT_WORLD,
        scope_id="project-world",
        scene_rect=_bounding_rect(item.rect for item in nodes),
        viewport_rect=viewport_rect,
        nodes=nodes,
        source_layout_revision=scene.layout_revision,
        source_viewport_revision=max(0, int(viewport_revision)),
        source_interaction_revision=interaction.interaction_revision,
        source_runtime_revision=max(0, int(runtime_revision)),
    )


def build_unified_minimap_snapshot(
    scene: UnifiedHierarchicalSceneProjection,
    *,
    band: UnifiedSemanticZoomBand,
    viewport_rect: SpatialRectProjection,
    interaction: SpatialInteractionSnapshot,
    failed_visual_entity_ids: Iterable[str] = (),
    viewport_revision: int = 0,
    runtime_revision: int = 0,
) -> SpatialMinimapSnapshot:
    """Project one minimap from the same Unified Scene and interaction facts."""

    failed = frozenset(str(item) for item in failed_visual_entity_ids)
    nodes: list[SpatialMinimapNodeProjection] = [
        SpatialMinimapNodeProjection(
            visual_entity_id=node.visual_entity_id,
            identity=node.identity.project_id,
            rect=SpatialRectProjection(
                node.membrane_scene_x,
                node.membrane_scene_y,
                node.width,
                node.height,
            ),
            selected=node.identity.project_id == interaction.selected_identity,
            focused=node.identity.project_id == interaction.camera_focus_target,
            failed=node.visual_entity_id in failed,
        )
        for node in scene.world.projects
    ]
    active = scene.active_project
    if active is not None and band is not UnifiedSemanticZoomBand.L0_WORLD_OVERVIEW:
        project_node = next(
            (
                item
                for item in scene.world.projects
                if item.identity.project_id == active.project_id
            ),
            None,
        )
        if project_node is not None:
            origin_x = project_node.structural_origin_x
            origin_y = project_node.structural_origin_y
            nodes.extend(
                SpatialMinimapNodeProjection(
                    visual_entity_id=module.visual_entity_id,
                    identity=module.source_view.identity.module_id,
                    rect=SpatialRectProjection(
                        origin_x + module.anchor_x,
                        origin_y + module.anchor_y,
                        module.width,
                        module.height,
                    ),
                    selected=(
                        module.source_view.identity.module_id
                        == interaction.selected_identity
                    ),
                    focused=(
                        module.source_view.identity.module_id
                        == interaction.camera_focus_target
                    ),
                    failed=module.visual_entity_id in failed,
                )
                for module in active.modules
            )
    node_tuple = tuple(nodes)
    return SpatialMinimapSnapshot(
        schema=SPATIAL_NAVIGATION_AIDS_SCHEMA,
        contract=SPATIAL_NAVIGATION_AIDS_CONTRACT,
        surface=SpatialViewportSurface.PROJECT_WORLD,
        scope_id="unified-scene",
        scene_rect=_bounding_rect(item.rect for item in node_tuple),
        viewport_rect=viewport_rect,
        nodes=node_tuple,
        source_layout_revision=max(
            scene.world.layout_revision,
            active.layout_revision if active is not None else 0,
        ),
        source_viewport_revision=max(0, int(viewport_revision)),
        source_interaction_revision=interaction.interaction_revision,
        source_runtime_revision=max(0, int(runtime_revision)),
    )


def build_internal_minimap_snapshot(
    scene: ProjectInternalSceneProjection,
    *,
    viewport_rect: SpatialRectProjection,
    interaction: SpatialInteractionSnapshot,
    failed_visual_entity_ids: Iterable[str] = (),
    viewport_revision: int = 0,
    runtime_revision: int = 0,
) -> SpatialMinimapSnapshot:
    failed = frozenset(str(item) for item in failed_visual_entity_ids)
    nodes = tuple(
        SpatialMinimapNodeProjection(
            visual_entity_id=node.visual_entity_id,
            identity=node.source_view.identity.module_id,
            rect=SpatialRectProjection(
                node.anchor_x,
                node.anchor_y,
                node.width,
                node.height,
            ),
            selected=node.source_view.identity.module_id == interaction.selected_identity,
            focused=node.source_view.identity.module_id == interaction.camera_focus_target,
            failed=node.visual_entity_id in failed,
        )
        for node in scene.modules
    )
    return SpatialMinimapSnapshot(
        schema=SPATIAL_NAVIGATION_AIDS_SCHEMA,
        contract=SPATIAL_NAVIGATION_AIDS_CONTRACT,
        surface=SpatialViewportSurface.PROJECT_INTERNAL,
        scope_id=scene.project_id,
        scene_rect=_bounding_rect(item.rect for item in nodes),
        viewport_rect=viewport_rect,
        nodes=nodes,
        source_layout_revision=scene.layout_revision,
        source_viewport_revision=max(0, int(viewport_revision)),
        source_interaction_revision=interaction.interaction_revision,
        source_runtime_revision=max(0, int(runtime_revision)),
    )


__all__ = [
    "SPATIAL_NAVIGATION_AIDS_SCHEMA",
    "SPATIAL_NAVIGATION_AIDS_CONTRACT",
    "DEFAULT_VIEWPORT_HISTORY_CAPACITY",
    "DEFAULT_ZOOM_HISTORY_RATIO_THRESHOLD",
    "DEFAULT_SPATIAL_CANVAS_MIN_HALF_EXTENT",
    "DEFAULT_SPATIAL_CANVAS_MARGIN_MULTIPLIER",
    "DEFAULT_SPATIAL_ITEM_MAX_SCREEN_SCALE",
    "SpatialViewportSurface",
    "SpatialRectProjection",
    "SpatialMinimapNodeProjection",
    "SpatialMinimapSnapshot",
    "SpatialViewportHistoryEntry",
    "SpatialViewportHistorySnapshot",
    "SpatialViewportHistoryStore",
    "expanded_spatial_scene_rect",
    "bounded_item_visual_scale",
    "zoom_history_checkpoint_is_meaningful",
    "viewport_history_record_from_snapshot",
    "build_project_minimap_snapshot",
    "build_unified_minimap_snapshot",
    "build_internal_minimap_snapshot",
]
