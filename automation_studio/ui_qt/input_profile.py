from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class CanvasInputProfile:
    profile_id: str
    label: str
    blank_left_drag: str = "pan"          # pan | select | none
    pan_button: str = "left"              # left | middle | right
    pan_modifier: str = "none"            # none | alt | ctrl | shift | space
    select_modifier: str = "shift"        # none | alt | ctrl | shift
    wheel_zoom: str = "ctrl"              # ctrl | always
    zoom_invert: bool = False
    append_select_modifier: str = "ctrl"  # reserved for later finer selection behavior


PRESET_PROFILES: dict[str, CanvasInputProfile] = {
    "automation_default": CanvasInputProfile(
        profile_id="automation_default",
        label="Automation 默认",
        blank_left_drag="pan",
        pan_button="left",
        pan_modifier="none",
        select_modifier="shift",
        wheel_zoom="ctrl",
    ),
    "csp": CanvasInputProfile(
        profile_id="csp",
        label="CSP 风格",
        blank_left_drag="select",
        pan_button="left",
        pan_modifier="alt",
        select_modifier="none",
        wheel_zoom="always",
    ),
    "comfyui": CanvasInputProfile(
        profile_id="comfyui",
        label="ComfyUI 风格",
        blank_left_drag="pan",
        pan_button="middle",
        pan_modifier="none",
        select_modifier="shift",
        wheel_zoom="always",
    ),
    "ue_blueprint": CanvasInputProfile(
        profile_id="ue_blueprint",
        label="UE 蓝图风格",
        blank_left_drag="select",
        pan_button="right",
        pan_modifier="none",
        select_modifier="none",
        wheel_zoom="always",
    ),
}


def profile_from_dict(data: dict) -> CanvasInputProfile:
    base = PRESET_PROFILES.get(str(data.get("profile_id", "")), PRESET_PROFILES["automation_default"])
    merged = asdict(base)
    for key in merged:
        if key in data:
            merged[key] = data[key]
    return CanvasInputProfile(**merged)


def get_preset(profile_id: str) -> CanvasInputProfile:
    preset = PRESET_PROFILES.get(profile_id, PRESET_PROFILES["automation_default"])
    return CanvasInputProfile(**asdict(preset))


class InputProfileStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (Path.cwd() / "config" / "editor_input_profile.json")

    def load(self) -> CanvasInputProfile:
        if not self.path.exists():
            return get_preset("automation_default")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return profile_from_dict(data)
        except Exception:
            pass
        return get_preset("automation_default")

    def save(self, profile: CanvasInputProfile) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(asdict(profile), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
