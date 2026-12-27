from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ViewportPanTargets:
    """Scrollbar targets for grab-style QGraphicsView panning.

    The pointer drags the canvas surface while the camera moves in the opposite
    direction. This is the established Blueprint GraphCanvas interaction and is
    shared by the spatial project canvases so users do not learn two pan models.
    """

    horizontal: int
    vertical: int


def grab_pan_scroll_targets(
    *,
    horizontal_value: int,
    vertical_value: int,
    delta_x: int,
    delta_y: int,
) -> ViewportPanTargets:
    return ViewportPanTargets(
        horizontal=int(horizontal_value) - int(delta_x),
        vertical=int(vertical_value) - int(delta_y),
    )


__all__ = ["ViewportPanTargets", "grab_pan_scroll_targets"]
