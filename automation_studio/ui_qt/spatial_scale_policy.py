from __future__ import annotations

from dataclasses import dataclass
from math import hypot
from typing import Iterable

SPATIAL_SCALE_POLICY_CONTRACT = (
    "bounded_viewport_culling_aggregation_and_accessible_focus_v0_1"
)


@dataclass(frozen=True, slots=True)
class SpatialScalePolicy:
    max_materialized_projects: int = 40
    max_materialized_modules: int = 120
    max_editing_relations: int = 120
    max_runtime_paths: int = 80
    max_aggregate_items: int = 4
    culling_margin_ratio: float = 0.35
    materialization_coalesce_ms: int = 48

    def normalized(self) -> "SpatialScalePolicy":
        return SpatialScalePolicy(
            max_materialized_projects=max(8, min(160, int(self.max_materialized_projects))),
            max_materialized_modules=max(24, min(600, int(self.max_materialized_modules))),
            max_editing_relations=max(16, min(600, int(self.max_editing_relations))),
            max_runtime_paths=max(16, min(400, int(self.max_runtime_paths))),
            max_aggregate_items=max(0, min(8, int(self.max_aggregate_items))),
            culling_margin_ratio=max(0.0, min(2.0, float(self.culling_margin_ratio))),
            materialization_coalesce_ms=max(
                16, min(500, int(self.materialization_coalesce_ms))
            ),
        )


@dataclass(frozen=True, slots=True)
class SpatialCandidate:
    identity: str
    x: float
    y: float
    width: float
    height: float

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2.0

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2.0


@dataclass(frozen=True, slots=True)
class SpatialAggregate:
    aggregate_id: str
    count: int
    center_x: float
    center_y: float
    member_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SpatialMaterializationPlan:
    source_count: int
    materialized_ids: tuple[str, ...]
    culled_ids: tuple[str, ...]
    aggregates: tuple[SpatialAggregate, ...]


def _intersects(
    candidate: SpatialCandidate,
    *,
    left: float,
    top: float,
    right: float,
    bottom: float,
) -> bool:
    return not (
        candidate.x + candidate.width < left
        or candidate.x > right
        or candidate.y + candidate.height < top
        or candidate.y > bottom
    )


def build_spatial_materialization_plan(
    candidates: Iterable[SpatialCandidate],
    *,
    viewport_x: float,
    viewport_y: float,
    viewport_width: float,
    viewport_height: float,
    maximum_items: int,
    pinned_ids: Iterable[str] = (),
    margin_ratio: float = 0.35,
    max_aggregate_items: int = 4,
) -> SpatialMaterializationPlan:
    """Return a deterministic, bounded presentation plan.

    This helper is editing/presentation-only.  It never changes navigation,
    identity, ordering, RuntimePlan or runtime facts.
    """

    ordered = tuple(sorted(candidates, key=lambda item: item.identity))
    if not ordered:
        return SpatialMaterializationPlan(0, (), (), ())

    maximum = max(1, int(maximum_items))
    margin = max(0.0, float(margin_ratio))
    left = float(viewport_x) - float(viewport_width) * margin
    top = float(viewport_y) - float(viewport_height) * margin
    right = float(viewport_x) + float(viewport_width) * (1.0 + margin)
    bottom = float(viewport_y) + float(viewport_height) * (1.0 + margin)
    center_x = float(viewport_x) + float(viewport_width) / 2.0
    center_y = float(viewport_y) + float(viewport_height) / 2.0

    by_id = {item.identity: item for item in ordered}
    pinned = tuple(sorted({str(item) for item in pinned_ids if str(item) in by_id}))
    visible = [
        item
        for item in ordered
        if _intersects(item, left=left, top=top, right=right, bottom=bottom)
    ]
    visible.sort(
        key=lambda item: (
            hypot(item.center_x - center_x, item.center_y - center_y),
            item.identity,
        )
    )
    remaining = [
        item
        for item in ordered
        if item.identity not in pinned and item not in visible
    ]
    remaining.sort(
        key=lambda item: (
            hypot(item.center_x - center_x, item.center_y - center_y),
            item.identity,
        )
    )

    selected: list[str] = list(pinned[:maximum])
    for item in (*visible, *remaining):
        if item.identity in selected:
            continue
        if len(selected) >= maximum:
            break
        selected.append(item.identity)

    selected_set = set(selected)
    culled = tuple(item.identity for item in ordered if item.identity not in selected_set)

    # Aggregate culled items into stable screen-independent quadrants.  The
    # aggregate is informational only and cannot be selected or activated.
    buckets: dict[int, list[SpatialCandidate]] = {}
    for identity in culled:
        item = by_id[identity]
        quadrant = (2 if item.center_y >= center_y else 0) + (
            1 if item.center_x >= center_x else 0
        )
        buckets.setdefault(quadrant, []).append(item)
    aggregates: list[SpatialAggregate] = []
    for quadrant in sorted(buckets)[: max(0, int(max_aggregate_items))]:
        members = sorted(buckets[quadrant], key=lambda item: item.identity)
        aggregates.append(
            SpatialAggregate(
                aggregate_id=f"aggregate:{quadrant}",
                count=len(members),
                center_x=sum(item.center_x for item in members) / len(members),
                center_y=sum(item.center_y for item in members) / len(members),
                member_ids=tuple(item.identity for item in members),
            )
        )

    return SpatialMaterializationPlan(
        source_count=len(ordered),
        materialized_ids=tuple(selected),
        culled_ids=culled,
        aggregates=tuple(aggregates),
    )


__all__ = [
    "SPATIAL_SCALE_POLICY_CONTRACT",
    "SpatialAggregate",
    "SpatialCandidate",
    "SpatialMaterializationPlan",
    "SpatialScalePolicy",
    "build_spatial_materialization_plan",
]
