from __future__ import annotations

from PySide6.QtCore import Qt

from automation_studio.ui_qt.input_profile import CanvasInputProfile

CANVAS_INTERACTION_POLICY_CONTRACT = (
    "shared_blueprint_and_spatial_canvas_input_profile_gesture_resolution_v0_1"
)


def button_name(button) -> str:
    if button == Qt.LeftButton:
        return "left"
    if button == Qt.MiddleButton:
        return "middle"
    if button == Qt.RightButton:
        return "right"
    return ""


def modifier_matches(modifiers, modifier_name: str, *, space_pressed: bool = False) -> bool:
    if modifier_name == "none":
        return not bool(
            modifiers
            & (Qt.AltModifier | Qt.ControlModifier | Qt.ShiftModifier | Qt.MetaModifier)
        )
    if modifier_name == "alt":
        return bool(modifiers & Qt.AltModifier)
    if modifier_name == "ctrl":
        return bool(modifiers & Qt.ControlModifier)
    if modifier_name == "shift":
        return bool(modifiers & Qt.ShiftModifier)
    if modifier_name == "space":
        return bool(space_pressed)
    return False


def is_pan_gesture(
    profile: CanvasInputProfile,
    *,
    button,
    modifiers,
    space_pressed: bool = False,
) -> bool:
    return (
        button_name(button) == profile.pan_button
        and modifier_matches(
            modifiers,
            profile.pan_modifier,
            space_pressed=space_pressed,
        )
    )


def should_zoom_wheel(profile: CanvasInputProfile, modifiers) -> bool:
    return profile.wheel_zoom == "always" or bool(modifiers & Qt.ControlModifier)


def stable_wheel_delta(event) -> int:
    angle = event.angleDelta()
    delta = angle.y()
    if delta == 0:
        delta = angle.x()
    if delta == 0:
        pixel = event.pixelDelta()
        delta = pixel.y() or pixel.x()
    return int(delta)


def pan_gesture_label(profile: CanvasInputProfile) -> str:
    modifier = {
        "none": "",
        "alt": "Alt + ",
        "ctrl": "Ctrl + ",
        "shift": "Shift + ",
        "space": "Space + ",
    }.get(profile.pan_modifier, "")
    button = {
        "left": "左键拖动",
        "middle": "中键拖动",
        "right": "右键拖动",
    }.get(profile.pan_button, "拖动")
    return f"{modifier}{button}"


__all__ = [
    "CANVAS_INTERACTION_POLICY_CONTRACT",
    "button_name",
    "modifier_matches",
    "is_pan_gesture",
    "should_zoom_wheel",
    "stable_wheel_delta",
    "pan_gesture_label",
]
