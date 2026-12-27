from __future__ import annotations

"""BC1 pure evidence classifiers used by the existing DR2 mapper.

This module has no mapper registry, Blueprint, RuntimePlan, Runner, Capture, Input,
or admission authority.  It only normalizes already-resolved Human Demonstration
observations into exact structural primitive descriptions.  The existing
HumanDemonstrationPrimitiveMapper remains the only source-specific DR2 mapper and
the existing NodeSpec registry remains the authoring vocabulary authority.
"""

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence


@dataclass(frozen=True, slots=True)
class KeyboardGroupEvidence:
    family: str
    keys: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MouseDragEvidence:
    button: str
    start_x: int
    start_y: int
    end_x: int
    end_y: int
    coordinate_space: str
    duration_ms: int


def select_exact_mouse_drag_activity_window(
    atomic_options: Sequence[tuple[Mapping[str, Any], Mapping[str, Any], list[int]]],
    activity_windows: Sequence[tuple[Mapping[str, Any], Mapping[str, Any], list[int]]],
) -> tuple[Mapping[str, Any], Mapping[str, Any], list[int]] | None:
    """Select only the exact activity window that is the union of drag atoms.

    This is structural evidence selection, not semantic inference. A valid
    candidate contains exactly one paired mouse-button atom plus one or more
    motion-stroke atoms, and the activity-window raw sequence set must equal the
    union of those atomic raw sequence sets.
    """

    if len(atomic_options) < 2:
        return None
    atom_kind_lists = [
        tuple(str(value) for value in option[1].get("segment_atom_kinds", []))
        for option in atomic_options
    ]
    flattened = [value for values in atom_kind_lists for value in values]
    if flattened.count("mouse_button_click") != 1:
        return None
    if flattened.count("mouse_motion_stroke") < 1:
        return None
    if any(
        value not in {"mouse_button_click", "mouse_motion_stroke"}
        for value in flattened
    ):
        return None
    atomic_union = {
        int(sequence)
        for _ref, _hypothesis, sequences in atomic_options
        for sequence in sequences
    }
    matches = []
    for option in activity_windows:
        kinds = [str(value) for value in option[1].get("segment_atom_kinds", [])]
        if kinds.count("mouse_button_click") != 1:
            continue
        if kinds.count("mouse_motion_stroke") < 1:
            continue
        if any(
            value not in {"mouse_button_click", "mouse_motion_stroke"}
            for value in kinds
        ):
            continue
        if {int(value) for value in option[2]} != atomic_union:
            continue
        matches.append(option)
    return matches[0] if len(matches) == 1 else None


def classify_keyboard_group(
    events: Sequence[Mapping[str, Any]],
    *,
    normalize_key: Callable[[str], str],
) -> KeyboardGroupEvidence | None:
    """Classify a complete multi-key lifecycle as hotkey or ordered sequence."""

    if not events:
        return None
    active: dict[str, int] = {}
    completed: list[tuple[str, int, int]] = []
    for event in sorted(events, key=lambda item: int(item.get("sequence", 0))):
        if str(event.get("device", "")) != "keyboard":
            return None
        action = str(event.get("action", ""))
        if action not in {"key_down", "key_up"}:
            return None
        try:
            key = normalize_key(str(event.get("control", "")))
            offset = int(event["offset_ms"])
        except Exception:
            return None
        if action == "key_down":
            if key in active:
                return None
            active[key] = offset
            continue
        started = active.pop(key, None)
        if started is None or offset < started:
            return None
        completed.append((key, started, offset))
    if active or len(completed) < 2:
        return None

    ordered = sorted(completed, key=lambda item: (item[1], item[2], item[0]))
    keys = tuple(item[0] for item in ordered)
    if len(set(keys)) != len(keys):
        return None
    if max(item[1] for item in ordered) <= min(item[2] for item in ordered):
        return KeyboardGroupEvidence("keyboard_hotkey", keys)
    if all(
        ordered[index][2] <= ordered[index + 1][1]
        for index in range(len(ordered) - 1)
    ):
        return KeyboardGroupEvidence("keyboard_key_sequence", keys)
    return None


def classify_mouse_drag(
    events: Sequence[Mapping[str, Any]],
    *,
    coordinate_space_map: Mapping[str, str],
    allowed_buttons: frozenset[str],
) -> MouseDragEvidence | None:
    """Recognize one exact press-motion-release drag lifecycle from evidence only."""

    ordered = sorted(events, key=lambda item: int(item.get("sequence", 0)))
    downs = [item for item in ordered if item.get("action") == "mouse_down"]
    ups = [item for item in ordered if item.get("action") == "mouse_up"]
    moves = [item for item in ordered if item.get("action") == "mouse_move"]
    if len(downs) != 1 or len(ups) != 1 or not moves:
        return None
    if any(
        str(item.get("device", "")) != "mouse"
        or str(item.get("action", "")) not in {"mouse_down", "mouse_move", "mouse_up"}
        for item in ordered
    ):
        return None

    down, up = downs[0], ups[0]
    button = str(down.get("control", "") or "").strip().lower()
    if button not in allowed_buttons:
        return None
    if button != str(up.get("control", "") or "").strip().lower():
        return None
    try:
        down_seq = int(down["sequence"])
        up_seq = int(up["sequence"])
        start_x, start_y = int(down["x"]), int(down["y"])
        end_x, end_y = int(up["x"]), int(up["y"])
        down_ms, up_ms = int(down["offset_ms"]), int(up["offset_ms"])
    except (KeyError, TypeError, ValueError):
        return None
    if down_seq >= up_seq or up_ms < down_ms:
        return None
    if any(
        not (down_seq < int(item.get("sequence", -1)) < up_seq)
        for item in moves
    ):
        return None
    spaces = [
        coordinate_space_map.get(str(item.get("coordinate_space", "") or ""))
        for item in [down, *moves, up]
    ]
    if any(item is None for item in spaces) or len(set(spaces)) != 1:
        return None
    if (start_x, start_y) == (end_x, end_y):
        return None
    return MouseDragEvidence(
        button=button,
        start_x=start_x,
        start_y=start_y,
        end_x=end_x,
        end_y=end_y,
        coordinate_space=str(spaces[0]),
        duration_ms=up_ms - down_ms,
    )


__all__ = [
    "KeyboardGroupEvidence",
    "MouseDragEvidence",
    "classify_keyboard_group",
    "classify_mouse_drag",
    "select_exact_mouse_drag_activity_window",
]
