"""Position-reference value contract; no transforms, state, or execution authority.

Pixel Capture context and entity position space are independent. World values
can be subtracted only within one explicitly declared, orthogonal XY reference.
There is deliberately no world-to-pixel projection in this contract.
Distance tolerances (including legacy *_px profile field names) are numeric
values in the active position reference's coordinate_unit; no automatic
calibration or unit conversion is performed. Pixel profiles retain pixel units.
"""
from typing import Any, Mapping

PIXEL_POSITION_SPACES = frozenset({"screen", "window_client"})
POSITION_SPACES = PIXEL_POSITION_SPACES | {"world"}


def coordinate_reference(space: str, value: Any = None) -> dict[str, Any]:
    if space != "world":
        if value:
            raise ValueError("coordinate_reference is only defined for world positions")
        return {}
    keys = {"namespace", "coordinate_frame_id", "coordinate_unit", "axes", "origin"}
    if not isinstance(value, Mapping) or set(value) != keys:
        raise ValueError("world coordinate_reference requires namespace/frame/unit/axes/origin")
    if any(not isinstance(value[k], str) or not value[k].strip() for k in keys - {"axes"}):
        raise ValueError("world coordinate_reference identifiers must be non-empty")
    if value["axes"] != ["x", "y"]:
        raise ValueError("world coordinate_reference requires orthogonal XY axes")
    return {k: value[k] for k in sorted(keys)}


def observation_coordinate_space(space: str, reference: Any, observation_space: str) -> str:
    coordinate_reference(space, reference)
    if space == "world":
        if observation_space not in PIXEL_POSITION_SPACES:
            raise ValueError("world positions require an explicit pixel observation_coordinate_space")
        return observation_space
    if observation_space and observation_space != space:
        raise ValueError("pixel observation_coordinate_space must match position space")
    return space
