from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AnchoredZoomCenter:
    """Scene-space camera center that keeps one scene anchor under one view point.

    QGraphicsView may shift its internal scrollbars when the transform or scene rect
    changes. The caller measures the anchor scene position before and immediately
    after applying the new transform, then recenters by the exact residual. This
    helper is pure and shared by both spatial canvases so repeated wheel events do
    not accumulate a directional bias.
    """

    x: float
    y: float


def anchored_zoom_center(
    *,
    anchor_before_x: float,
    anchor_before_y: float,
    anchor_after_x: float,
    anchor_after_y: float,
    center_after_x: float,
    center_after_y: float,
) -> AnchoredZoomCenter:
    return AnchoredZoomCenter(
        x=float(center_after_x) + float(anchor_before_x) - float(anchor_after_x),
        y=float(center_after_y) + float(anchor_before_y) - float(anchor_after_y),
    )


def clamped_zoom_target(
    *,
    current_zoom: float,
    factor: float,
    minimum: float,
    maximum: float,
) -> float | None:
    """Return a bounded zoom target or ``None`` when the limit is already reached.

    The caller must skip every transform/centering operation when ``None`` is
    returned. This prevents integer-scrollbar quantization from being written
    back into the camera on wheel events that cannot change zoom.
    """

    current = max(float(minimum), min(float(maximum), float(current_zoom)))
    target = max(float(minimum), min(float(maximum), current * float(factor)))
    if abs(target - current) <= 1e-12:
        return None
    return target


def anchor_residual(
    *,
    anchor_before_x: float,
    anchor_before_y: float,
    anchor_after_x: float,
    anchor_after_y: float,
) -> tuple[float, float]:
    return (
        float(anchor_before_x) - float(anchor_after_x),
        float(anchor_before_y) - float(anchor_after_y),
    )


__all__ = [
    "AnchoredZoomCenter",
    "anchored_zoom_center",
    "anchor_residual",
    "clamped_zoom_target",
]
