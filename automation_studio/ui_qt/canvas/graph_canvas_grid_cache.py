from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from typing import Any

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap


@dataclass(frozen=True)
class GridCacheSnapshot:
    valid: bool
    tile_pixels: int
    scale: float
    viewport_dpr: float
    effective_dpr: float
    line_primitives: int

    def to_dict(self) -> dict[str, bool | float | int]:
        return {
            "valid": self.valid,
            "tile_pixels": self.tile_pixels,
            "scale": round(self.scale, 6),
            "viewport_dpr": round(self.viewport_dpr, 4),
            "effective_dpr": round(self.effective_dpr, 6),
            "line_primitives": self.line_primitives,
        }


class GraphCanvasGridTileCache:
    """Scale-aware texture cache for the current GraphCanvas background grid.

    The cache is purely a paint optimization.  It owns no Scene objects and does
    not alter Blueprint, selection, navigation, or Runtime semantics.  A cached
    texture is rebuilt only when zoom, device-pixel ratio, spacing, or colors
    change; pan and ordinary item updates reuse the same texture.
    """

    def __init__(
        self,
        *,
        minor_spacing: int,
        major_spacing: int,
        background: QColor,
        minor_color: QColor,
        major_color: QColor,
    ) -> None:
        if minor_spacing <= 0 or major_spacing <= 0:
            raise ValueError("grid spacing must be positive")
        if major_spacing % minor_spacing != 0:
            raise ValueError("major grid spacing must be a multiple of minor spacing")
        self._minor_spacing = int(minor_spacing)
        self._major_spacing = int(major_spacing)
        self._background = QColor(background)
        self._minor_color = QColor(minor_color)
        self._major_color = QColor(major_color)
        self._cache_key: tuple[Any, ...] | None = None
        self._tile: QPixmap | None = None
        self._brush: QBrush | None = None
        self._scale = 0.0
        self._viewport_dpr = 0.0
        self._effective_dpr = 0.0
        self._tile_pixels = 0
        self._line_primitives = 0

    def invalidate(self) -> None:
        self._cache_key = None
        self._tile = None
        self._brush = None
        self._scale = 0.0
        self._viewport_dpr = 0.0
        self._effective_dpr = 0.0
        self._tile_pixels = 0
        self._line_primitives = 0

    @staticmethod
    def _color_key(color: QColor) -> int:
        return int(color.rgba())

    def _key_for(self, scale: float, viewport_dpr: float) -> tuple[Any, ...]:
        safe_scale = max(0.000001, abs(float(scale or 1.0)))
        safe_dpr = max(0.25, float(viewport_dpr or 1.0))
        effective_dpr = safe_scale * safe_dpr
        tile_pixels = max(1, int(ceil(self._major_spacing * effective_dpr)))
        return (
            round(safe_scale, 8),
            round(safe_dpr, 6),
            tile_pixels,
            self._minor_spacing,
            self._major_spacing,
            self._color_key(self._background),
            self._color_key(self._minor_color),
            self._color_key(self._major_color),
        )

    def _rebuild(self, scale: float, viewport_dpr: float) -> None:
        safe_scale = max(0.000001, abs(float(scale or 1.0)))
        safe_dpr = max(0.25, float(viewport_dpr or 1.0))
        effective_dpr = safe_scale * safe_dpr
        tile_pixels = max(1, int(ceil(self._major_spacing * effective_dpr)))

        tile = QPixmap(tile_pixels, tile_pixels)
        # The texture's logical size is one major-grid cell in Scene units.
        # Qt then maps those logical units through the current view transform,
        # so the cached pixels land 1:1 on the active screen and remain crisp.
        tile.setDevicePixelRatio(effective_dpr)
        tile.fill(self._background)

        tile_painter = QPainter(tile)
        try:
            tile_painter.setRenderHint(QPainter.Antialiasing, True)
            tile_painter.setPen(QPen(self._minor_color, 1.0))
            line_primitives = 0
            position = self._minor_spacing
            while position < self._major_spacing:
                tile_painter.drawLine(
                    QPointF(float(position), 0.0),
                    QPointF(float(position), float(self._major_spacing)),
                )
                tile_painter.drawLine(
                    QPointF(0.0, float(position)),
                    QPointF(float(self._major_spacing), float(position)),
                )
                line_primitives += 2
                position += self._minor_spacing

            # One major line on each tile's origin is sufficient because the
            # texture repeats exactly every major-spacing Scene units.
            tile_painter.setPen(QPen(self._major_color, 1.0))
            tile_painter.drawLine(
                QPointF(0.0, 0.0),
                QPointF(float(self._major_spacing), 0.0),
            )
            tile_painter.drawLine(
                QPointF(0.0, 0.0),
                QPointF(0.0, float(self._major_spacing)),
            )
            line_primitives += 2
        finally:
            tile_painter.end()

        self._tile = tile
        self._brush = QBrush(tile)
        self._scale = safe_scale
        self._viewport_dpr = safe_dpr
        self._effective_dpr = effective_dpr
        self._tile_pixels = tile_pixels
        self._line_primitives = line_primitives
        self._cache_key = self._key_for(safe_scale, safe_dpr)

    def draw(
        self,
        painter: QPainter,
        rect: QRectF,
        *,
        scale: float,
        viewport_dpr: float,
        recorder=None,
    ) -> None:
        key = self._key_for(scale, viewport_dpr)
        if self._cache_key != key or self._brush is None:
            if recorder is not None:
                recorder.increment("background_grid_cache_misses")
                rebuild_started = recorder.begin()
            else:
                rebuild_started = 0
            self._rebuild(scale, viewport_dpr)
            if recorder is not None:
                recorder.increment("background_grid_cache_rebuilds")
                recorder.increment("background_grid_lines", self._line_primitives)
                recorder.end("background_grid_cache_rebuild", rebuild_started)
        elif recorder is not None:
            recorder.increment("background_grid_cache_hits")

        # A texture brush performs one tiled fill rather than reconstructing and
        # issuing hundreds of line primitives on every FullViewportUpdate paint.
        painter.save()
        try:
            painter.setBrushOrigin(QPointF(0.0, 0.0))
            painter.fillRect(rect, self._brush)
        finally:
            painter.restore()
        if recorder is not None:
            recorder.increment("background_grid_tile_blits")

    def snapshot(self) -> GridCacheSnapshot:
        return GridCacheSnapshot(
            valid=self._brush is not None and self._cache_key is not None,
            tile_pixels=self._tile_pixels,
            scale=self._scale,
            viewport_dpr=self._viewport_dpr,
            effective_dpr=self._effective_dpr,
            line_primitives=self._line_primitives,
        )


__all__ = ["GraphCanvasGridTileCache", "GridCacheSnapshot"]
