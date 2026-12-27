from __future__ import annotations

"""BC2 visual-target abstraction over already-committed Human Demonstration evidence.

The abstraction consumes the SceneState that HD1 already stored at the exact HD7
"before" anchor.  It never reopens pixels, captures a frame, runs a recognizer, or
creates a second perception authority.  A dynamic target is admitted only when
independent demonstrations already agree on one canonical SceneState navigation
entity id while its observed position changes.  Click-to-target offset must remain
exactly stable; coordinates are never averaged.
"""

from dataclasses import dataclass
from typing import Any, Mapping, Sequence


@dataclass(frozen=True, slots=True)
class SceneTargetBindingEvidence:
    target_id: str
    button: str
    navigation_path: str
    coordinate_space: str
    offset_x: int
    offset_y: int
    observed_click_points: tuple[tuple[int, int], ...]
    observed_target_points: tuple[tuple[int, int], ...]
    scene_frame_ids: tuple[str, ...]
    navigation_evidence_ids: tuple[str, ...]


def _point(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, Mapping) or "x" not in value or "y" not in value:
        return None
    try:
        return int(round(float(value["x"]))), int(round(float(value["y"])))
    except (TypeError, ValueError):
        return None


def derive_scene_target_binding(
    observations: Sequence[Mapping[str, Any]],
    *,
    coordinate_space_map: Mapping[str, str],
    allowed_buttons: frozenset[str],
) -> SceneTargetBindingEvidence | None:
    """Return one stable dynamic SceneState target binding or fail closed."""

    normalized: list[
        tuple[str, str, str, int, int, tuple[int, int], tuple[int, int], str, tuple[str, ...]]
    ] = []
    for observation in observations:
        if list(observation.get("segment_atom_kinds", []) or []) != ["mouse_button_click"]:
            return None
        events = list(observation.get("events", []) or [])
        if len(events) != 2 or [str(item.get("action", "")) for item in events] != [
            "mouse_down",
            "mouse_up",
        ]:
            return None
        down, up = events
        button = str(down.get("control", "") or "").strip().lower()
        if button not in allowed_buttons or button != str(up.get("control", "") or "").strip().lower():
            return None
        try:
            click_down = (int(down["x"]), int(down["y"]))
            click_up = (int(up["x"]), int(up["y"]))
        except (KeyError, TypeError, ValueError):
            return None
        if click_down != click_up:
            return None

        click_space = coordinate_space_map.get(str(down.get("coordinate_space", "") or ""))
        up_space = coordinate_space_map.get(str(up.get("coordinate_space", "") or ""))
        if click_space is None or click_space != up_space:
            return None

        scene = observation.get("before_scene_state")
        if not isinstance(scene, Mapping) or scene.get("fresh") is not True:
            return None
        scene_space = coordinate_space_map.get(str(scene.get("coordinate_space", "") or ""))
        if scene_space is None or scene_space != click_space:
            return None
        perception = scene.get("perception")
        if not isinstance(perception, Mapping):
            return None
        if perception.get("scene_state_consumes_only_accepted_resolved_evidence") is not True:
            return None

        navigation = scene.get("navigation")
        if not isinstance(navigation, Mapping) or navigation.get("target_visible") is not True:
            return None
        target_id = str(navigation.get("target_id", "") or "").strip()
        if not target_id:
            return None
        target_point = _point(navigation.get("target_position"))
        if target_point is None:
            return None
        evidence_ids = tuple(
            sorted(
                {
                    str(item)
                    for item in list(navigation.get("evidence_ids", []) or [])
                    if str(item or "").strip()
                }
            )
        )
        if not evidence_ids:
            return None

        offset_x = click_down[0] - target_point[0]
        offset_y = click_down[1] - target_point[1]
        normalized.append(
            (
                target_id,
                button,
                click_space,
                offset_x,
                offset_y,
                click_down,
                target_point,
                str(scene.get("frame_id", "") or ""),
                evidence_ids,
            )
        )

    if len(normalized) < 2:
        return None
    identities = {(item[0], item[1], item[2], item[3], item[4]) for item in normalized}
    if len(identities) != 1:
        return None
    click_points = tuple(item[5] for item in normalized)
    target_points = tuple(item[6] for item in normalized)
    # BC2 is specifically the dynamic-target branch. Exact repeated coordinates
    # stay on the simpler BC1 target.point path.
    if len(set(click_points)) < 2 or len(set(target_points)) < 2:
        return None

    target_id, button, coordinate_space, offset_x, offset_y = next(iter(identities))
    frame_ids = tuple(item[7] for item in normalized)
    evidence_ids = tuple(sorted({value for item in normalized for value in item[8]}))
    return SceneTargetBindingEvidence(
        target_id=target_id,
        button=button,
        navigation_path="navigation.target_position",
        coordinate_space=coordinate_space,
        offset_x=offset_x,
        offset_y=offset_y,
        observed_click_points=click_points,
        observed_target_points=target_points,
        scene_frame_ids=frame_ids,
        navigation_evidence_ids=evidence_ids,
    )


__all__ = [
    "SceneTargetBindingEvidence",
    "derive_scene_target_binding",
]
