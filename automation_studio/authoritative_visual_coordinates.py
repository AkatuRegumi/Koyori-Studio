from __future__ import annotations

"""A0.5 authoritative Live Canvas coordinate mapping.

This module maps the currently displayed authoritative frame between:
- viewport coordinates in the letterboxed Qt canvas;
- frame-local source pixels;
- the frame's declared canonical coordinate space.

It is geometry only. It owns no capture, Runner, RuntimePlan, input, observer,
authoring, model, or scheduler authority.
"""

from dataclasses import dataclass
import math
from typing import Any, Mapping


AUTHORITATIVE_VISUAL_COORDINATE_SCHEMA = "authoritative_visual_coordinate_mapping_v0_1"
AUTHORITATIVE_VISUAL_COORDINATE_CONTRACT = (
    "authoritative_frame_identity_letterbox_aware_viewport_source_pixel_and_"
    "canonical_coordinate_roundtrip_no_capture_no_runner_no_runtimeplan_no_input_"
    "no_authoring_no_scheduler_v0_1"
)

COORDINATE_OK = "COORDINATE_OK"
COORDINATE_POINT_OUTSIDE_IMAGE = "COORDINATE_POINT_OUTSIDE_IMAGE"
COORDINATE_RECT_EMPTY = "COORDINATE_RECT_EMPTY"
COORDINATE_FRAME_INVALID = "COORDINATE_FRAME_INVALID"
COORDINATE_VIEWPORT_INVALID = "COORDINATE_VIEWPORT_INVALID"


def physical_screen_point(
    x: int, y: int, coordinate_space: str, *, frame_region: Any,
) -> tuple[int, int]:
    if coordinate_space == "screen":
        return x, y
    if coordinate_space in {"capture", "region"}:
        left, top, width, height = _region(frame_region)
        if 0 <= x < width and 0 <= y < height:
            return left + x, top + y
        raise AuthoritativeVisualCoordinateError(COORDINATE_POINT_OUTSIDE_IMAGE)
    raise AuthoritativeVisualCoordinateError("EXECUTION_SCOPE_COORDINATE_SPACE_MISMATCH", coordinate_space)


def screen_point_in_region(point: tuple[int, int], region: Any) -> bool:
    left, top, width, height = _region(region)
    x, y = point
    return left <= x < left + width and top <= y < top + height


class AuthoritativeVisualCoordinateError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


@dataclass(frozen=True, slots=True)
class VisualGeometryIdentity:
    authority_epoch: int
    publication_sequence: int
    frame_id: str
    coordinate_space: str
    capture_region: tuple[int, int, int, int]
    content_size: tuple[int, int]
    backend_generation: int
    source_generation: int
    device_generation: int
    window_generation: int
    materialization_id: str

    @property
    def lineage_key(self) -> tuple[Any, ...]:
        return (
            self.coordinate_space,
            self.capture_region,
            self.content_size,
            int(self.backend_generation),
            int(self.source_generation),
            int(self.device_generation),
            int(self.window_generation),
            self.materialization_id,
        )

    @property
    def exact_frame_key(self) -> tuple[Any, ...]:
        return (
            int(self.authority_epoch),
            int(self.publication_sequence),
            self.frame_id,
            *self.lineage_key,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "authority_epoch": int(self.authority_epoch),
            "publication_sequence": int(self.publication_sequence),
            "frame_id": self.frame_id,
            "coordinate_space": self.coordinate_space,
            "capture_region": list(self.capture_region),
            "content_size": list(self.content_size),
            "backend_generation": int(self.backend_generation),
            "source_generation": int(self.source_generation),
            "device_generation": int(self.device_generation),
            "window_generation": int(self.window_generation),
            "materialization_id": self.materialization_id,
        }


@dataclass(frozen=True, slots=True)
class VisualPointMapping:
    ok: bool
    reason: str
    viewport_point: tuple[float, float]
    frame_local_point: tuple[float, float] | None = None
    coordinate_point: tuple[float, float] | None = None
    normalized_point: tuple[float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "reason": self.reason,
            "viewport_point": list(self.viewport_point),
            "frame_local_point": (
                list(self.frame_local_point) if self.frame_local_point is not None else []
            ),
            "coordinate_point": (
                list(self.coordinate_point) if self.coordinate_point is not None else []
            ),
            "normalized_point": (
                list(self.normalized_point) if self.normalized_point is not None else []
            ),
        }


@dataclass(frozen=True, slots=True)
class VisualRegionSelection:
    ok: bool
    reason: str
    frame_local_rect: tuple[int, int, int, int] | None = None
    coordinate_rect: tuple[int, int, int, int] | None = None
    normalized_rect: tuple[float, float, float, float] | None = None
    viewport_rect: tuple[float, float, float, float] | None = None
    geometry_identity: VisualGeometryIdentity | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_COORDINATE_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_COORDINATE_CONTRACT,
            "ok": bool(self.ok),
            "reason": self.reason,
            "frame_local_rect": list(self.frame_local_rect or ()),
            "coordinate_rect": list(self.coordinate_rect or ()),
            "normalized_rect": list(self.normalized_rect or ()),
            "viewport_rect": list(self.viewport_rect or ()),
            "geometry_identity": (
                self.geometry_identity.to_dict()
                if self.geometry_identity is not None
                else {}
            ),
            "authoring_committed": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
        }


def _positive_pair(value: Any, field: str) -> tuple[int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise AuthoritativeVisualCoordinateError(COORDINATE_FRAME_INVALID, field)
    result = (int(value[0]), int(value[1]))
    if result[0] <= 0 or result[1] <= 0:
        raise AuthoritativeVisualCoordinateError(COORDINATE_FRAME_INVALID, field)
    return result


def _region(value: Any) -> tuple[int, int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise AuthoritativeVisualCoordinateError(
            COORDINATE_FRAME_INVALID, "capture_region"
        )
    result = tuple(int(item) for item in value)
    if result[2] <= 0 or result[3] <= 0:
        raise AuthoritativeVisualCoordinateError(
            COORDINATE_FRAME_INVALID, "capture_region"
        )
    return result  # type: ignore[return-value]


def geometry_identity_from_projection(
    projection: Mapping[str, Any],
) -> VisualGeometryIdentity:
    root = dict(projection or {})
    raw_frame = root.get("frame")
    frame = dict(raw_frame) if isinstance(raw_frame, Mapping) else {}
    content_size = _positive_pair(frame.get("content_size"), "content_size")
    capture_region = _region(frame.get("capture_region"))
    if capture_region[2:] != content_size:
        raise AuthoritativeVisualCoordinateError(
            COORDINATE_FRAME_INVALID,
            "capture_region size must equal content_size",
        )
    frame_id = str(frame.get("frame_id", "") or "").strip()
    coordinate_space = str(frame.get("coordinate_space", "") or "").strip()
    if not frame_id or not coordinate_space:
        raise AuthoritativeVisualCoordinateError(
            COORDINATE_FRAME_INVALID, "frame_id/coordinate_space"
        )
    return VisualGeometryIdentity(
        authority_epoch=int(root.get("authority_epoch", 0) or 0),
        publication_sequence=int(root.get("publication_sequence", 0) or 0),
        frame_id=frame_id,
        coordinate_space=coordinate_space,
        capture_region=capture_region,
        content_size=content_size,
        backend_generation=int(frame.get("backend_generation", 0) or 0),
        source_generation=int(frame.get("source_generation", 0) or 0),
        device_generation=int(frame.get("device_generation", 0) or 0),
        window_generation=int(frame.get("window_generation", 0) or 0),
        materialization_id=str(frame.get("materialization_id", "") or ""),
    )


@dataclass(frozen=True, slots=True)
class VisualViewportTransform:
    identity: VisualGeometryIdentity
    viewport_size: tuple[int, int]
    image_viewport_rect: tuple[float, float, float, float]
    scale: float

    @classmethod
    def build(
        cls,
        projection: Mapping[str, Any],
        *,
        viewport_width: int,
        viewport_height: int,
    ) -> "VisualViewportTransform":
        viewport_width = int(viewport_width)
        viewport_height = int(viewport_height)
        if viewport_width <= 0 or viewport_height <= 0:
            raise AuthoritativeVisualCoordinateError(COORDINATE_VIEWPORT_INVALID)
        identity = geometry_identity_from_projection(projection)
        source_width, source_height = identity.content_size
        scale = min(
            viewport_width / source_width,
            viewport_height / source_height,
        )
        target_width = source_width * scale
        target_height = source_height * scale
        left = (viewport_width - target_width) / 2.0
        top = (viewport_height - target_height) / 2.0
        return cls(
            identity=identity,
            viewport_size=(viewport_width, viewport_height),
            image_viewport_rect=(left, top, target_width, target_height),
            scale=scale,
        )

    def contains_viewport_point(self, x: float, y: float) -> bool:
        left, top, width, height = self.image_viewport_rect
        return (
            left <= float(x) <= left + width
            and top <= float(y) <= top + height
        )

    def clamp_viewport_point(self, x: float, y: float) -> tuple[float, float]:
        left, top, width, height = self.image_viewport_rect
        return (
            min(max(float(x), left), left + width),
            min(max(float(y), top), top + height),
        )

    def viewport_to_source(
        self,
        x: float,
        y: float,
        *,
        clamp: bool = False,
    ) -> VisualPointMapping:
        viewport_point = (float(x), float(y))
        if not self.contains_viewport_point(*viewport_point):
            if not clamp:
                return VisualPointMapping(
                    False, COORDINATE_POINT_OUTSIDE_IMAGE, viewport_point
                )
            viewport_point = self.clamp_viewport_point(*viewport_point)

        left, top, _width, _height = self.image_viewport_rect
        source_width, source_height = self.identity.content_size
        local_x = min(
            max((viewport_point[0] - left) / self.scale, 0.0),
            float(source_width),
        )
        local_y = min(
            max((viewport_point[1] - top) / self.scale, 0.0),
            float(source_height),
        )
        capture_left, capture_top, _cw, _ch = self.identity.capture_region
        return VisualPointMapping(
            True,
            COORDINATE_OK,
            viewport_point,
            frame_local_point=(local_x, local_y),
            coordinate_point=(
                capture_left + local_x,
                capture_top + local_y,
            ),
            normalized_point=(
                local_x / source_width,
                local_y / source_height,
            ),
        )

    def source_to_viewport(
        self, local_x: float, local_y: float
    ) -> tuple[float, float]:
        source_width, source_height = self.identity.content_size
        local_x = min(max(float(local_x), 0.0), float(source_width))
        local_y = min(max(float(local_y), 0.0), float(source_height))
        left, top, _width, _height = self.image_viewport_rect
        return (
            left + local_x * self.scale,
            top + local_y * self.scale,
        )

    def coordinate_to_viewport(
        self, coordinate_x: float, coordinate_y: float
    ) -> tuple[float, float]:
        capture_left, capture_top, _width, _height = self.identity.capture_region
        return self.source_to_viewport(
            float(coordinate_x) - capture_left,
            float(coordinate_y) - capture_top,
        )

    def viewport_rect_to_selection(
        self,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        *,
        minimum_source_span: int = 1,
    ) -> VisualRegionSelection:
        start = self.viewport_to_source(start_x, start_y, clamp=True)
        end = self.viewport_to_source(end_x, end_y, clamp=True)
        if start.frame_local_point is None or end.frame_local_point is None:
            return VisualRegionSelection(False, COORDINATE_RECT_EMPTY)

        x0, y0 = start.frame_local_point
        x1, y1 = end.frame_local_point
        pixel_left = math.floor(min(x0, x1))
        pixel_top = math.floor(min(y0, y1))
        pixel_right = math.ceil(max(x0, x1))
        pixel_bottom = math.ceil(max(y0, y1))
        source_width, source_height = self.identity.content_size
        pixel_left = max(0, min(source_width, pixel_left))
        pixel_top = max(0, min(source_height, pixel_top))
        pixel_right = max(0, min(source_width, pixel_right))
        pixel_bottom = max(0, min(source_height, pixel_bottom))
        width = pixel_right - pixel_left
        height = pixel_bottom - pixel_top
        if width < int(minimum_source_span) or height < int(minimum_source_span):
            return VisualRegionSelection(False, COORDINATE_RECT_EMPTY)

        capture_left, capture_top, _cw, _ch = self.identity.capture_region
        viewport_left, viewport_top = self.source_to_viewport(
            pixel_left, pixel_top
        )
        viewport_right, viewport_bottom = self.source_to_viewport(
            pixel_right, pixel_bottom
        )
        return VisualRegionSelection(
            True,
            COORDINATE_OK,
            frame_local_rect=(pixel_left, pixel_top, width, height),
            coordinate_rect=(
                capture_left + pixel_left,
                capture_top + pixel_top,
                width,
                height,
            ),
            normalized_rect=(
                pixel_left / source_width,
                pixel_top / source_height,
                width / source_width,
                height / source_height,
            ),
            viewport_rect=(
                viewport_left,
                viewport_top,
                viewport_right - viewport_left,
                viewport_bottom - viewport_top,
            ),
            geometry_identity=self.identity,
        )

    def coordinate_rect_to_viewport(
        self,
        coordinate_rect: tuple[int, int, int, int] | list[int],
    ) -> tuple[float, float, float, float]:
        if len(coordinate_rect) != 4:
            raise AuthoritativeVisualCoordinateError(
                COORDINATE_FRAME_INVALID, "coordinate_rect"
            )
        x, y, width, height = (int(value) for value in coordinate_rect)
        if width <= 0 or height <= 0:
            raise AuthoritativeVisualCoordinateError(COORDINATE_RECT_EMPTY)
        capture_left, capture_top, capture_width, capture_height = (
            self.identity.capture_region
        )
        if (
            x < capture_left
            or y < capture_top
            or x + width > capture_left + capture_width
            or y + height > capture_top + capture_height
        ):
            raise AuthoritativeVisualCoordinateError(
                COORDINATE_FRAME_INVALID,
                "coordinate_rect outside capture_region",
            )
        left, top = self.coordinate_to_viewport(x, y)
        right, bottom = self.coordinate_to_viewport(x + width, y + height)
        return (left, top, right - left, bottom - top)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": AUTHORITATIVE_VISUAL_COORDINATE_SCHEMA,
            "contract": AUTHORITATIVE_VISUAL_COORDINATE_CONTRACT,
            "identity": self.identity.to_dict(),
            "viewport_size": list(self.viewport_size),
            "image_viewport_rect": list(self.image_viewport_rect),
            "scale": float(self.scale),
            "mapping_authority_only": True,
            "authoring_committed": False,
            "capture_authority": False,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "scheduler_authority": False,
        }


def authoritative_visual_coordinate_authority_facts() -> dict[str, Any]:
    return {
        "schema": AUTHORITATIVE_VISUAL_COORDINATE_SCHEMA,
        "contract": AUTHORITATIVE_VISUAL_COORDINATE_CONTRACT,
        "letterbox_aware": True,
        "source_pixel_roundtrip": True,
        "canonical_coordinate_roundtrip": True,
        "geometry_lineage_bound": True,
        "exact_frame_identity_available": True,
        "authoring_authority": False,
        "capture_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "scheduler_authority": False,
    }


__all__ = [
    "AUTHORITATIVE_VISUAL_COORDINATE_SCHEMA",
    "AUTHORITATIVE_VISUAL_COORDINATE_CONTRACT",
    "COORDINATE_OK",
    "COORDINATE_POINT_OUTSIDE_IMAGE",
    "COORDINATE_RECT_EMPTY",
    "COORDINATE_FRAME_INVALID",
    "COORDINATE_VIEWPORT_INVALID",
    "AuthoritativeVisualCoordinateError",
    "VisualGeometryIdentity",
    "VisualPointMapping",
    "VisualRegionSelection",
    "geometry_identity_from_projection",
    "VisualViewportTransform",
    "authoritative_visual_coordinate_authority_facts",
]
